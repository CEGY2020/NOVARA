# Onboarding forms by job / site type

The onboarding page (`onboarding.html`) and the printable PDFs are both built from one file:

`forms/form-definitions.json`

Adding a job or site type means adding a definition to that file. No page code changes are needed.

## How the file is organized

- `intakeEmail`: address printed on the PDFs and used by the email fallback (`forms@oipl.app`).
- `sharedSections`: sections used by every type: company/contractor, site contact, property/site, utility accounts, notes, attachments/photos.
- `sharedSectionsBefore` / `sharedSectionsAfter`: which shared sections appear before and after the type-specific sections.
- `types`: one entry per job/site type.

Each type has:

| Key | Meaning |
|---|---|
| `id` | Stable slug (lowercase letters, digits, hyphens). Stored on the job as `formType`. |
| `name` | Full name shown on the type card, form banner, and PDF title. |
| `shortName` | Short name used in email subjects. |
| `description` | One line shown on the type card and PDF. |
| `defaultProjectType` | `AEM` or `PHEEP`, preselected in the Program field. |
| `pdfFile` | File name of the printable PDF under `forms/pdf/`. |
| `sections` | Type-specific sections, each with a `title`, optional `help`, and `fields`. |

Each field has:

| Key | Meaning |
|---|---|
| `id` | Unique within the type (including shared fields). Stored as the key in `formData`. |
| `label` | Field label. |
| `type` | `text`, `textarea`, `number`, `email`, `tel`, `date`, `select`, `radio`, `checkbox`, or `checkboxes`. |
| `units` | Optional units shown after the label, e.g. `BTU/h`, `gal`, `°F`. |
| `required` | `true` if the field must be filled in. |
| `options` | For `select`, `radio`, `checkboxes`: list of strings or `{ "value", "label" }`. |
| `help` | Optional help text under the field. |
| `width` | `full`, `half`, `third`, or `quarter` of the row. |
| `newRow` | `true` to start this field on a new row. |
| `maxLength`, `min`, `max`, `placeholder` | Optional limits and placeholder. |
| `mapsTo` | Shared fields only: copies the answer to a job field (`company`, `projectType`, `propertyName`, `propertyAddress`, `contactName`, `contactEmail`, `contactPhone`, `notes`). |
| `prefill` | Shared fields only: prefill from the signed-in user (`company`, `fullName`, `email`). |

## Add a new type

1. Copy an existing entry in `types` and give it a new `id`, `name`, and `pdfFile`.
2. Edit its `sections` and `fields`.
3. Check the JSON is valid: `python3 -m json.tool forms/form-definitions.json > /dev/null`.
4. Rebuild the PDFs: `python3 tools/build-form-pdfs.py` (needs `pip install reportlab`).
5. Commit `forms/form-definitions.json` and `forms/pdf/`.

The new type then appears as a card on the new-job step, and its PDF is listed under "Prefer paper?".

Do not rename a field `id` after jobs have used it; saved answers are stored under that id.

## Files

- `forms/form-definitions.json` — form definitions.
- `forms/form-renderer.js` — renders a type's form and collects/validates answers.
- `forms/form-renderer.css` — form styles.
- `tools/build-form-pdfs.py` — builds the fillable PDFs.
- `forms/pdf/*.pdf` — printable, fillable forms. Completed scans or photos go to `forms@oipl.app`.

## Saved data

A submitted job stores `formType` (the type id) and `formData` (an object of field id → answer) through `POST`/`PUT /api/onboarding-jobs`. Shared answers that map to job fields are also saved in those job fields. Jobs created before typed forms have no `formType`; opening one shows the original fields and offers to choose a type.
