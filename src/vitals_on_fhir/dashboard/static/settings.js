/* SPDX-License-Identifier: AGPL-3.0-or-later */

/*
 * The dashboard's Settings screen (ADR-0008).
 *
 * GET /settings lists every setting the page shows, where each value comes
 * from (built-in default, config.yaml, the environment, the command line) and
 * whether config.yaml can be written. Values set by the environment or the
 * command line are locked, since they win over the file. Storage, network and
 * demo mode are shown only. The access token is never shown: the server says
 * only whether one is set.
 *
 * Edits are kept on the page until "Save and apply", which sends them with
 * PUT /settings. The server checks them, writes config.yaml and applies them
 * without a restart; a 400 names each refused field. When the file cannot be
 * written the page shows the changes as YAML to copy instead.
 *
 * app.js calls window.vofSettings(api) once, passing what this screen needs
 * from it: authHeaders(), showView(name) and afterApply().
 */

(function () {
  "use strict";

  var ADAPTER_LABELS = {
    mock: "mock: heart rate",
    "mock-bp": "mock-bp: blood pressure",
    "mock-bp-backlog": "mock-bp-backlog: blood pressure, with stored readings",
    "mock-spo2": "mock-spo2: oxygen saturation",
    "mock-temp": "mock-temp: body temperature",
    "mock-weight": "mock-weight: body weight",
    miband10: "miband10: Xiaomi Smart Band 10",
    bp: "bp: blood-pressure cuff",
    spo2: "spo2: pulse oximeter",
    temp: "temp: thermometer",
    weight: "weight: scale",
  };

  // Shown in this order; others the server lists are added after them.
  var ADAPTER_ORDER = [
    "mock",
    "mock-bp",
    "mock-spo2",
    "mock-temp",
    "mock-weight",
    "mock-bp-backlog",
    "miband10",
    "bp",
    "spo2",
    "temp",
    "weight",
  ];

  var RANGE_PAIRS = [
    ["hr_min", "hr_max"],
    ["bp_systolic_min", "bp_systolic_max"],
    ["bp_diastolic_min", "bp_diastolic_max"],
    ["spo2_min", "spo2_max"],
    ["temp_min", "temp_max"],
    ["weight_min", "weight_max"],
  ];

  // Settings whose change reconnects the device (settings_editor.DEVICE_FIELDS).
  var DEVICE_FIELDS = ["adapter", "device_name", "device_user_id", "mock_interval", "timezone"];
  var NUMBER_FIELDS = ["mock_interval"];
  RANGE_PAIRS.forEach(function (pair) {
    NUMBER_FIELDS.push(pair[0], pair[1]);
  });

  var COMMON_ZONES = ["local", "UTC"];

  window.vofSettings = function (api) {
    var data = null; // the last GET /settings answer
    var edits = {}; // field -> text typed, only where it differs from data
    var serverErrors = {}; // field -> reason, from the last refused save
    var els = {};

    function $(id) {
      return document.getElementById(id);
    }

    function cache() {
      els.button = $("settings-button");
      els.view = $("settings-view");
      els.back = $("settings-back");
      els.bar = $("settings-bar");
      els.barTitle = $("settings-bar-title");
      els.barText = $("settings-bar-text");
      els.discard = $("settings-discard");
      els.save = $("settings-save");
      els.showYaml = $("settings-show-yaml");
      els.applied = $("settings-applied");
      els.appliedText = $("settings-applied-text");
      els.error = $("settings-error");
      els.errorText = $("settings-error-text");
      els.readonly = $("settings-readonly");
      els.readonlyText = $("settings-readonly-text");
      els.configPath = $("set-config-path");
      els.configNote = $("set-config-note");
      els.adapter = $("set-adapter");
      els.zoneList = $("set-zone-list");
      els.tokenDot = $("set-token-dot");
      els.tokenTitle = $("set-token-title");
      els.tokenText = $("set-token-text");
      els.yamlCard = $("set-yaml");
      els.yaml = $("settings-yaml");
      els.copy = $("settings-copy");
      els.inputs = Array.prototype.slice.call(els.view.querySelectorAll(".set-input"));
    }

    // ---------------------------------------------------------------------
    // Values: what the server has, what was typed, and their text forms.

    function text(value) {
      return value === null || value === undefined ? "" : String(value);
    }

    function savedText(field) {
      return text(data.fields[field].value);
    }

    function currentText(field) {
      return Object.prototype.hasOwnProperty.call(edits, field) ? edits[field] : savedText(field);
    }

    function changedFields() {
      return Object.keys(edits);
    }

    // The value sent for *field*: a number for numeric fields, null for empty.
    function wireValue(field) {
      var raw = currentText(field).trim();
      if (raw === "") {
        return null;
      }
      if (NUMBER_FIELDS.indexOf(field) !== -1 || field === "device_user_id") {
        return Number(raw);
      }
      return raw;
    }

    // Checks the page can make before asking the server; it checks again.
    function localErrors() {
      var errors = {};
      changedFields().forEach(function (field) {
        var raw = currentText(field).trim();
        if (NUMBER_FIELDS.indexOf(field) !== -1 && (raw === "" || !isFinite(Number(raw)))) {
          errors[field] = "Enter a number.";
        }
      });
      if (has("mock_interval") && !errors.mock_interval && Number(currentText("mock_interval")) <= 0) {
        errors.mock_interval = "Must be more than 0 seconds.";
      }
      if (has("device_user_id")) {
        var user = currentText("device_user_id").trim();
        if (user !== "" && !/^\d+$/.test(user)) {
          errors.device_user_id = "A whole number from 0 to 254.";
        } else if (user !== "" && Number(user) > 254) {
          errors.device_user_id = "A whole number from 0 to 254.";
        }
      }
      RANGE_PAIRS.forEach(function (pair) {
        if (!has(pair[0]) && !has(pair[1])) {
          return;
        }
        var low = Number(currentText(pair[0]));
        var high = Number(currentText(pair[1]));
        if (!errors[pair[0]] && !errors[pair[1]] && isFinite(low) && isFinite(high) && low >= high) {
          errors[pair[0]] = "The lowest value must be below the highest.";
        }
      });
      ["timezone", "search_timezone"].forEach(function (field) {
        if (has(field) && !knownZone(currentText(field).trim())) {
          errors[field] =
            "Not a time zone this browser knows: use local, UTC or a name like Europe/London.";
        }
      });
      return errors;
    }

    function has(field) {
      return Object.prototype.hasOwnProperty.call(edits, field);
    }

    function knownZone(zone) {
      if (zone === "local") {
        return true;
      }
      try {
        new Intl.DateTimeFormat("en", { timeZone: zone });
        return true;
      } catch (err) {
        return false;
      }
    }

    function canSave() {
      return data && data.writable && !data.save_blocked;
    }

    // ---------------------------------------------------------------------
    // Drawing.

    function badgeFor(field) {
      var info = data.fields[field];
      if (info.source === "env" || info.source === "cli") {
        var where = info.source === "env" ? "Environment" : "Command line";
        return { text: where + " · " + info.set_by, kind: "src-env" };
      }
      if (has(field)) {
        return { text: "Edited", kind: "src-edited" };
      }
      if (info.source === "config") {
        return { text: "config.yaml", kind: "src-config" };
      }
      return { text: "Default", kind: "src-default" };
    }

    function setBadge(node, badge) {
      node.textContent = badge.text;
      node.className = "src-badge " + badge.kind;
    }

    function fillAdapters() {
      var current = savedText("adapter");
      var tokenSet = data.token.set;
      var names = ADAPTER_ORDER.slice();
      (data.mock_adapters || []).concat(data.real_adapters || []).forEach(function (name) {
        if (names.indexOf(name) === -1) {
          names.push(name);
        }
      });
      var simulated = document.createElement("optgroup");
      simulated.label = "Simulated";
      var real = document.createElement("optgroup");
      real.label = tokenSet ? "Real devices" : "Real devices (need an access token)";
      names.forEach(function (name) {
        var isMock = (data.mock_adapters || []).indexOf(name) !== -1;
        var option = document.createElement("option");
        option.value = name;
        option.textContent = ADAPTER_LABELS[name] || name;
        option.disabled = !isMock && !tokenSet;
        (isMock ? simulated : real).appendChild(option);
      });
      els.adapter.replaceChildren(simulated, real);
      // A third-party adapter class path in use.
      if (names.indexOf(current) === -1) {
        var other = document.createElement("optgroup");
        other.label = "Other";
        var option = document.createElement("option");
        option.value = current;
        option.textContent = current;
        other.appendChild(option);
        els.adapter.appendChild(other);
      }
    }

    function fillZones() {
      var zones = COMMON_ZONES.slice();
      if (typeof Intl.supportedValuesOf === "function") {
        try {
          zones = zones.concat(Intl.supportedValuesOf("timeZone"));
        } catch (err) {
          /* keep the common ones */
        }
      }
      els.zoneList.replaceChildren();
      zones.forEach(function (zone) {
        var option = document.createElement("option");
        option.value = zone;
        els.zoneList.appendChild(option);
      });
    }

    function showFixed() {
      els.view.querySelectorAll("[data-show]").forEach(function (node) {
        var field = node.getAttribute("data-show");
        var value = data.fields[field].value;
        if (field === "store_max") {
          node.textContent = Number(value).toLocaleString();
        } else if (field === "demo_mode") {
          node.textContent = data.token.set
            ? "Not in use: a token is set"
            : "On: no token is set, so the API and this page need none";
        } else if (field === "host") {
          node.textContent = text(value);
          var note = document.createElement("span");
          note.className = "hint-inline";
          note.textContent = isLoopback(value) ? " (this computer only)" : " (reachable from the network)";
          node.appendChild(note);
        } else {
          node.textContent = text(value);
        }
      });
      els.configPath.textContent = data.config_path;
      if (!data.writable) {
        els.configNote.textContent = "The service cannot write to it.";
      } else if (!data.config_exists) {
        els.configNote.textContent = "It does not exist yet: saving creates it.";
      } else {
        els.configNote.textContent =
          "The file the service read at startup. Saving writes only the values you changed, and keeps your comments.";
      }
      els.tokenTitle.textContent = data.token.set ? "Set" : "Not set";
      els.tokenText.textContent = data.token.set
        ? data.token.set_by
          ? "from " + data.token.set_by
          : ""
        : "demo mode: simulated data only, no token needed";
      els.tokenDot.className = "status-dot " + (data.token.set ? "is-ok" : "is-warn");
    }

    function isLoopback(host) {
      return host === "localhost" || /^127\./.test(host) || host === "::1";
    }

    function render() {
      var errors = localErrors();
      Object.keys(serverErrors).forEach(function (field) {
        if (!errors[field]) {
          errors[field] = serverErrors[field];
        }
      });

      els.inputs.forEach(function (input) {
        var field = input.getAttribute("data-field");
        var info = data.fields[field];
        if (document.activeElement !== input || !has(field)) {
          input.value = currentText(field);
        }
        // A field stays editable where the file is read-only: the edits become
        // the YAML to copy.
        var locked = !info.editable;
        input.disabled = locked && input.tagName === "SELECT";
        input.readOnly = locked;
        input.classList.toggle("is-edited", has(field));
        input.classList.toggle("is-invalid", !!errors[field]);
        input.setAttribute("aria-invalid", errors[field] ? "true" : "false");

        var wrap = input.closest(".set-field");
        if (wrap) {
          setBadge(wrap.querySelector(".src-badge"), badgeFor(field));
          var hint = wrap.querySelector(".set-hint");
          if (errors[field]) {
            hint.textContent = errors[field];
          } else if (info.source === "env" || info.source === "cli") {
            hint.textContent =
              "Set by " + info.set_by + ", which wins over config.yaml. Change it there and restart.";
          } else {
            hint.textContent = hint.getAttribute("data-hint");
          }
          hint.classList.toggle("is-error", !!errors[field]);
        }
      });

      els.view.querySelectorAll("tr[data-low]").forEach(function (row) {
        var low = row.getAttribute("data-low");
        var high = row.getAttribute("data-high");
        var pick = has(low) ? low : has(high) ? high : data.fields[low].source !== "default" ? low : high;
        setBadge(row.querySelector(".src-badge"), badgeFor(pick));
        row.querySelector(".set-error").textContent = errors[low] || errors[high] || "";
      });

      var changed = changedFields();
      var count = changed.length;
      var errorCount = Object.keys(errors).length;
      els.bar.hidden = count === 0;
      els.barTitle.textContent = count + (count === 1 ? " unsaved change" : " unsaved changes");
      if (errorCount) {
        els.barText.textContent = "Fix the fields marked in red before saving.";
      } else if (!canSave()) {
        els.barText.textContent = "They cannot be saved from here: copy them into config.yaml instead.";
      } else if (changed.some(isDeviceField)) {
        els.barText.textContent = "Saving writes them to config.yaml and reconnects to the device.";
      } else {
        els.barText.textContent = "Saving writes them to config.yaml and applies them without restarting.";
      }
      els.save.hidden = !canSave();
      els.save.disabled = errorCount > 0;
      els.showYaml.hidden = canSave();

      els.readonly.hidden = canSave();
      els.readonlyText.textContent = data.save_blocked
        ? data.save_blocked
        : data.config_path +
          " cannot be written by the service (in a container it is usually mounted read-only), so changes cannot be saved from this page. Copy the YAML at the end of this page into the file and restart the service.";
      els.yamlCard.hidden = canSave();
      els.yaml.textContent = count
        ? changed
            .map(function (field) {
              return field + ": " + yamlScalar(wireValue(field));
            })
            .join("\n")
        : "# No changes yet";
    }

    function isDeviceField(field) {
      return DEVICE_FIELDS.indexOf(field) !== -1;
    }

    function yamlScalar(value) {
      if (value === null) {
        return "null";
      }
      if (typeof value === "number") {
        return String(value);
      }
      return /^[A-Za-z][A-Za-z0-9_./+-]*$/.test(value) && !/^(true|false|null|yes|no|on|off)$/i.test(value)
        ? value
        : JSON.stringify(value);
    }

    // ---------------------------------------------------------------------
    // Talking to the server.

    function load() {
      return fetch("/settings", { headers: api.authHeaders() }).then(function (response) {
        if (!response.ok) {
          throw new Error("HTTP " + response.status);
        }
        return response.json();
      });
    }

    function useData(answer) {
      data = answer;
      fillAdapters();
      showFixed();
      render();
    }

    function showError(message) {
      els.errorText.textContent = message || "";
      els.error.hidden = !message;
    }

    function save() {
      var changed = changedFields();
      if (!changed.length || Object.keys(localErrors()).length) {
        return;
      }
      var body = {};
      changed.forEach(function (field) {
        body[field] = wireValue(field);
      });
      var reconnects = changed.some(isDeviceField);
      els.save.disabled = true;
      showError("");
      els.applied.hidden = true;
      fetch("/settings", {
        method: "PUT",
        headers: api.authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ changes: body }),
      })
        .then(function (response) {
          return response.json().then(
            function (json) {
              return { status: response.status, json: json };
            },
            function () {
              return { status: response.status, json: {} };
            }
          );
        })
        .then(function (result) {
          if (result.status === 200) {
            edits = {};
            serverErrors = {};
            useData(result.json);
            els.appliedText.textContent = reconnects
              ? "Reconnected to the device with the new values. Readings already stored are kept."
              : "The new values apply from the next reading.";
            els.applied.hidden = false;
            els.applied.scrollIntoView({ block: "nearest" });
            api.afterApply(reconnects);
            return;
          }
          if (result.status === 400 && result.json.errors) {
            serverErrors = result.json.errors;
            var general = serverErrors.settings;
            showError(general || "Some changes were refused: see the fields marked in red.");
          } else {
            showError(result.json.message || "The settings could not be saved (HTTP " + result.status + ").");
          }
          render();
        })
        .catch(function () {
          showError("Could not reach the server. Is vitals-on-fhir running?");
          render();
        });
    }

    // ---------------------------------------------------------------------
    // Screen switching.

    function open() {
      showError("");
      els.applied.hidden = true;
      api.showView("settings");
      load()
        .then(useData)
        .catch(function () {
          showError("Could not read the settings from the server.");
        });
    }

    function close() {
      api.showView("app");
    }

    function onInput(event) {
      var input = event.target;
      var field = input.getAttribute("data-field");
      if (!field || !data || !data.fields[field].editable) {
        return;
      }
      if (input.value === savedText(field)) {
        delete edits[field];
      } else {
        edits[field] = input.value;
      }
      delete serverErrors[field];
      els.applied.hidden = true;
      render();
    }

    function copyYaml() {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(els.yaml.textContent).then(function () {
          els.copy.textContent = "Copied";
          window.setTimeout(function () {
            els.copy.textContent = "Copy";
          }, 1500);
        });
      }
    }

    cache();
    fillZones();
    els.button.addEventListener("click", function () {
      if (els.view.hidden) {
        open();
      } else {
        close();
      }
    });
    els.back.addEventListener("click", close);
    els.discard.addEventListener("click", function () {
      edits = {};
      serverErrors = {};
      showError("");
      render();
    });
    els.save.addEventListener("click", save);
    els.copy.addEventListener("click", copyYaml);
    els.view.addEventListener("input", onInput);
    els.view.addEventListener("change", onInput);

    return {
      // Show the Settings button once connected, if the server has the endpoint.
      probe: function () {
        els.button.hidden = true;
        load()
          .then(function (answer) {
            data = answer;
            els.button.hidden = false;
          })
          .catch(function () {
            /* no Settings screen on this server */
          });
      },
      // Forget everything on disconnect: the next session may use another token.
      reset: function () {
        data = null;
        edits = {};
        serverErrors = {};
        els.button.hidden = true;
      },
    };
  };
})();
