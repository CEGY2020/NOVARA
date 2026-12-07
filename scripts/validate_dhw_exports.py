"""Read-only DREAM CSV preflight. No AWS writes or inferred system IDs."""
import csv
import io
import json
import sys
import zipfile
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from itertools import combinations
from pathlib import Path


def utc(value):
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if stamp.utcoffset() is None:
        raise ValueError('timezone required')
    return stamp.astimezone(timezone.utc)


def inspect_csv(raw):
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
    required = {'Timestamp (UTC)', 'T1 (F)', 'T2 (F)'}
    if not required.issubset(reader.fieldnames or []):
        raise ValueError('missing required columns')
    readings = {}
    skipped = invalid = duplicates = conflicts = 0
    for row in reader:
        a, b = row.get('T1 (F)'), row.get('T2 (F)')
        if not a and not b and not row.get('Relay State'):
            skipped += 1
            continue
        try:
            stamp = utc(row['Timestamp (UTC)'])
            pair = Decimal(a), Decimal(b)
            if not all(v.is_finite() for v in pair):
                raise ValueError('nonfinite')
        except (ValueError, TypeError, InvalidOperation):
            invalid += 1
            continue
        if stamp in readings:
            duplicates += 1
            conflicts += readings[stamp] != pair
            continue
        readings[stamp] = pair
    times = sorted(readings)
    gaps = Counter(int((b-a).total_seconds()) for a,b in zip(times,times[1:]))
    return readings, {'count':len(times), 'first':times[0].isoformat() if times else None,
        'last':times[-1].isoformat() if times else None,
        'interval_seconds':gaps.most_common(1)[0][0] if gaps else None,
        'blank_rows':skipped, 'invalid_rows':invalid, 'duplicate_rows':duplicates,
        'conflicting_rows':conflicts}


def preflight(manifest):
    start,end = utc(manifest['start']),utc(manifest['end'])
    if start >= end:
        raise ValueError('invalid date window')
    reports, series = {}, {}
    for entry in manifest['files']:
        key = entry['system_key']
        if not key or key in reports:
            raise ValueError('unique explicit system_key required')
        with zipfile.ZipFile(entry['archive']) as archive:
            matches = [m for m in archive.infolist() if m.filename == entry['member']]
            if len(matches) != 1 or matches[0].file_size > 50_000_000:
                raise ValueError('missing, ambiguous or oversized CSV')
            readings, info = inspect_csv(archive.read(matches[0]))
        flags = []
        if not readings: flags.append('no_data')
        if readings and (min(readings) > start or max(readings) < end):
            flags.append('incomplete_requested_window')
        if readings and not any(start <= t <= end for t in readings):
            flags.append('outside_requested_window')
        if info['interval_seconds'] != 900: flags.append('not_15_minute')
        if info['invalid_rows'] or info['conflicting_rows']: flags.append('invalid_or_conflicting_rows')
        if entry.get('mapping_verified') is not True: flags.append('mapping_unverified')
        info['flags'] = flags
        reports[key], series[key] = info, readings
    comparisons = []
    for a,b in combinations(series,2):
        common = series[a].keys() & series[b].keys()
        same = sum(series[a][t] == series[b][t] for t in common)
        # Exact equality flags for review, not proof of identity.
        if len(common) >= 10 and same / len(common) >= .95:
            comparisons.append({'systems':[a,b], 'overlap':len(common), 'matching':same})
            for key in (a,b):
                if 'possible_duplicate_source' not in reports[key]['flags']:
                    reports[key]['flags'].append('possible_duplicate_source')
    return {'systems':reports,'possible_duplicate_sources':comparisons,
            'ready_for_review':all(not r['flags'] for r in reports.values()) and bool(reports),
            'database_written':False}


if __name__ == '__main__':
    print(json.dumps(preflight(json.loads(Path(sys.argv[1]).read_text())), indent=2))
