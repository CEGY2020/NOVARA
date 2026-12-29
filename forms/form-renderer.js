/* Data-driven onboarding form renderer.
 * Reads forms/form-definitions.json and builds a form for one job/site type.
 * Adding a job/site type only requires editing the definitions file (see FORMS.md).
 */
(function () {
  "use strict";
  var DEFINITIONS_URL = "forms/form-definitions.json";
  var cache = null;

  function load() {
    if (cache) return Promise.resolve(cache);
    return fetch(DEFINITIONS_URL, { cache: "no-cache" }).then(function (res) {
      if (!res.ok) throw new Error("Could not load form definitions (" + res.status + ")");
      return res.json();
    }).then(function (defs) {
      if (!defs || !Array.isArray(defs.types)) throw new Error("Form definitions are not valid.");
      cache = defs;
      return defs;
    });
  }

  function getType(defs, typeId) {
    return (defs.types || []).filter(function (t) { return t.id === typeId; })[0] || null;
  }

  function sharedById(defs, id) {
    return (defs.sharedSections || []).filter(function (s) { return s.id === id; })[0] || null;
  }

  function sectionsFor(defs, typeId) {
    var type = getType(defs, typeId);
    if (!type) return [];
    var before = (defs.sharedSectionsBefore || []).map(function (id) { return sharedById(defs, id); }).filter(Boolean);
    var after = (defs.sharedSectionsAfter || []).map(function (id) { return sharedById(defs, id); }).filter(Boolean);
    return before.concat(type.sections || []).concat(after);
  }

  function fieldsFor(defs, typeId) {
    var out = [];
    sectionsFor(defs, typeId).forEach(function (s) { (s.fields || []).forEach(function (f) { out.push(f); }); });
    return out;
  }

  function optionValue(o) { return typeof o === "string" ? o : String(o.value); }
  function optionLabel(o) { return typeof o === "string" ? o : String(o.label || o.value); }

  function labelText(field) {
    return field.label + (field.units ? " (" + field.units + ")" : "");
  }

  function makeHelp(field) {
    if (!field.help) return null;
    var h = document.createElement("span");
    h.className = "opl-help";
    h.textContent = field.help;
    return h;
  }

  function renderField(field, prefix, values, user) {
    var wrap = document.createElement("div");
    wrap.className = "opl-field opl-w-" + (field.width || "full") + (field.newRow ? " opl-new-row" : "");
    wrap.setAttribute("data-field-id", field.id);
    var name = prefix + field.id;
    var value = values && values[field.id] !== undefined && values[field.id] !== null ? values[field.id] : undefined;
    if (value === undefined && user && field.prefill && user[field.prefill]) value = user[field.prefill];
    var type = field.type || "text";

    if (type === "radio" || type === "checkboxes") {
      var fs = document.createElement("fieldset");
      fs.className = "opl-group";
      var legend = document.createElement("legend");
      legend.textContent = labelText(field) + (field.required ? " *" : "");
      fs.appendChild(legend);
      (field.options || []).forEach(function (o, i) {
        var lab = document.createElement("label");
        lab.className = "opl-choice";
        var input = document.createElement("input");
        input.type = type === "radio" ? "radio" : "checkbox";
        input.name = name;
        input.value = optionValue(o);
        input.id = name + "-" + i;
        input.setAttribute("data-field-id", field.id);
        if (type === "radio") {
          if (value !== undefined && String(value) === optionValue(o)) input.checked = true;
        } else if (Array.isArray(value) ? value.map(String).indexOf(optionValue(o)) !== -1 : String(value || "") === optionValue(o)) {
          input.checked = true;
        }
        lab.appendChild(input);
        lab.appendChild(document.createTextNode(" " + optionLabel(o)));
        fs.appendChild(lab);
      });
      var gh = makeHelp(field);
      if (gh) fs.appendChild(gh);
      wrap.appendChild(fs);
      return wrap;
    }

    if (type === "checkbox") {
      var cl = document.createElement("label");
      cl.className = "opl-choice opl-single";
      var cb = document.createElement("input");
      cb.type = "checkbox";
      cb.name = name;
      cb.id = name;
      cb.setAttribute("data-field-id", field.id);
      cb.checked = value === true || value === "true" || value === "Yes";
      cl.appendChild(cb);
      cl.appendChild(document.createTextNode(" " + labelText(field)));
      wrap.appendChild(cl);
      return wrap;
    }

    var label = document.createElement("label");
    label.setAttribute("for", name);
    label.appendChild(document.createTextNode(labelText(field)));
    if (field.required) {
      var star = document.createElement("span");
      star.className = "opl-req";
      star.textContent = " *";
      label.appendChild(star);
    } else if (!/optional/i.test(field.label)) {
      var opt = document.createElement("span");
      opt.className = "opl-optional";
      opt.textContent = "";
    }
    var control;
    if (type === "textarea") {
      control = document.createElement("textarea");
      control.rows = 3;
    } else if (type === "select") {
      control = document.createElement("select");
      var blank = document.createElement("option");
      blank.value = "";
      blank.textContent = "Select…";
      control.appendChild(blank);
      (field.options || []).forEach(function (o) {
        var op = document.createElement("option");
        op.value = optionValue(o);
        op.textContent = optionLabel(o);
        control.appendChild(op);
      });
    } else {
      control = document.createElement("input");
      control.type = ["number", "email", "tel", "date"].indexOf(type) !== -1 ? type : "text";
      if (type === "number") {
        control.step = "any";
        control.inputMode = "decimal";
        if (field.min !== undefined) control.min = String(field.min);
        if (field.max !== undefined) control.max = String(field.max);
      }
    }
    control.id = name;
    control.name = name;
    control.setAttribute("data-field-id", field.id);
    if (field.required) control.required = true;
    if (field.maxLength) control.maxLength = field.maxLength;
    if (field.placeholder) control.placeholder = field.placeholder;
    if (field.autocomplete) control.autocomplete = field.autocomplete;
    if (value !== undefined) control.value = String(value);
    label.appendChild(control);
    var help = makeHelp(field);
    if (help) label.appendChild(help);
    wrap.appendChild(label);
    return wrap;
  }

  /* Render the sections for typeId into container. */
  function render(container, defs, typeId, options) {
    options = options || {};
    var prefix = options.prefix || "f-";
    container.textContent = "";
    container.setAttribute("data-form-type", typeId);
    container.setAttribute("data-prefix", prefix);
    sectionsFor(defs, typeId).forEach(function (section) {
      var sec = document.createElement("section");
      sec.className = "opl-section";
      sec.setAttribute("data-section-id", section.id);
      var h = document.createElement("h3");
      h.textContent = section.title;
      sec.appendChild(h);
      if (section.help) {
        var p = document.createElement("p");
        p.className = "opl-section-help";
        p.textContent = section.help;
        sec.appendChild(p);
      }
      var grid = document.createElement("div");
      grid.className = "opl-grid";
      (section.fields || []).forEach(function (f) {
        grid.appendChild(renderField(f, prefix, options.values || {}, options.user || null));
      });
      sec.appendChild(grid);
      container.appendChild(sec);
    });
  }

  function readField(container, prefix, field) {
    var name = prefix + field.id;
    var type = field.type || "text";
    if (type === "radio") {
      var checked = container.querySelector('input[type="radio"][name="' + name + '"]:checked');
      return checked ? checked.value : "";
    }
    if (type === "checkboxes") {
      return Array.prototype.map.call(container.querySelectorAll('input[type="checkbox"][name="' + name + '"]:checked'), function (i) { return i.value; });
    }
    if (type === "checkbox") {
      var cb = container.querySelector('[name="' + name + '"]');
      return !!(cb && cb.checked);
    }
    var el = container.querySelector('[name="' + name + '"]');
    return el ? String(el.value).trim() : "";
  }

  function isEmpty(v) {
    if (Array.isArray(v)) return v.length === 0;
    if (typeof v === "boolean") return false;
    return !String(v || "").trim();
  }

  /* Collect answers. Returns {ok, errors:[{id,label,message}], formData, mapped}. */
  function collect(container, defs, typeId) {
    var prefix = container.getAttribute("data-prefix") || "f-";
    var errors = [];
    var formData = {};
    var mapped = {};
    fieldsFor(defs, typeId).forEach(function (field) {
      var v = readField(container, prefix, field);
      var el = container.querySelector('[name="' + prefix + field.id + '"]');
      if (field.required && isEmpty(v)) {
        errors.push({ id: field.id, label: field.label, message: field.label + " is required." });
      } else if ((field.type === "email") && v && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(v)) {
        errors.push({ id: field.id, label: field.label, message: field.label + " is not a valid email." });
      } else if (field.type === "number" && v !== "" && isNaN(Number(v))) {
        errors.push({ id: field.id, label: field.label, message: field.label + " must be a number." });
      } else if (el && el.validity && !el.validity.valid && el.validity.badInput) {
        errors.push({ id: field.id, label: field.label, message: field.label + " is not valid." });
      }
      if (field.maxLength && typeof v === "string" && v.length > field.maxLength) {
        errors.push({ id: field.id, label: field.label, message: field.label + " must be " + field.maxLength + " characters or fewer." });
      }
      formData[field.id] = v;
      if (field.mapsTo) mapped[field.mapsTo] = typeof v === "string" ? v : (Array.isArray(v) ? v.join(", ") : String(v));
    });
    return { ok: errors.length === 0, errors: errors, formData: formData, mapped: mapped };
  }

  function focusField(container, fieldId) {
    var el = container.querySelector('[data-field-id="' + fieldId + '"] input, [data-field-id="' + fieldId + '"] select, [data-field-id="' + fieldId + '"] textarea, input[data-field-id="' + fieldId + '"]');
    if (!el) el = container.querySelector('[data-field-id="' + fieldId + '"]');
    if (el && el.focus) {
      el.focus();
      if (el.scrollIntoView) el.scrollIntoView({ block: "center" });
    }
  }

  function displayValue(v) {
    if (Array.isArray(v)) return v.join(", ");
    if (typeof v === "boolean") return v ? "Yes" : "No";
    return v === undefined || v === null ? "" : String(v);
  }

  /* Human-readable lines grouped by section, for the email fallback. */
  function summaryLines(defs, typeId, formData, options) {
    options = options || {};
    var type = getType(defs, typeId);
    var lines = [];
    lines.push("Job / site type: " + (type ? type.name : typeId));
    sectionsFor(defs, typeId).forEach(function (section) {
      var rows = [];
      (section.fields || []).forEach(function (f) {
        var v = formData ? formData[f.id] : "";
        var text = displayValue(v);
        if (!text && !f.required) return;
        if (options.skipMappedNotes && f.mapsTo === "notes") return;
        rows.push(f.label + (f.units ? " (" + f.units + ")" : "") + ": " + text);
      });
      if (rows.length) {
        lines.push("");
        lines.push(section.title + ":");
        rows.forEach(function (r) { lines.push("  " + r); });
      }
    });
    return lines;
  }

  window.OPLForms = {
    load: load,
    getType: getType,
    sectionsFor: sectionsFor,
    fieldsFor: fieldsFor,
    render: render,
    collect: collect,
    focusField: focusField,
    summaryLines: summaryLines,
    displayValue: displayValue
  };
})();
