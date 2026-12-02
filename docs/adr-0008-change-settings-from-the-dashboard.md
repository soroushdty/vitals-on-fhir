<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->

# ADR-0008 — Change settings from the dashboard

- **Status:** Accepted
- **Date:** 2026-12
- **Deciders:** Soroush Dianaty
- **Context tags:** api, dashboard, config, security

## Context

Every setting lives in `config.yaml`, `.env` or the environment, and is read
once at startup. To change a plausible range or the device, the user edits a
text file and restarts the service. A Settings page in the dashboard would let
them do it from the browser.

That would be the first way to change the service from the browser, other
than the simulated scenario (`PUT /mock/scenario`). The FHIR API stays
read-only (FR-11); this is about the service's own configuration, not about
FHIR resources. Four things constrain it:

1. **Precedence.** Command-line arguments and the environment (`VOF_…`, `.env`)
   win over `config.yaml` (FR-CFG-2). A page that saved to `config.yaml` a value
   the environment also sets would appear to save and change nothing.
2. **The token.** `VOF_API_TOKEN` protects the API and the dashboard. If the
   page could set it, anyone who had the token once could replace it and lock
   the owner out, and the token would travel from the browser over plain HTTP.
   `config.yaml.example` already says the token never belongs in that file.
3. **Demo mode** has no token, so nothing would protect a settings form. On the
   default loopback address only this computer can reach it; on another
   address anyone on the network could.
4. **Settings are wired at startup.** The adapter, the validator chain and the
   store are built from them in `cli.py`.

## Decision

1. **The dashboard gets a Settings page** showing every setting, where each
   value comes from (built-in default, `config.yaml`, environment, command
   line), and the file the service reads.
2. **Three groups can be changed there:**
   - the device: `adapter`, `device_name`, `device_user_id`, `mock_interval`;
   - the plausible ranges: `hr_*`, `bp_*`, `spo2_*`, `temp_*`, `weight_*`;
   - the time zones: `timezone`, `search_timezone`.
3. **Shown, not changeable:** `patient_id` and `store_max` (changing them
   mid-session would mix two patients or drop stored readings), and `host`,
   `port` and `demo_mode` (a browser could expose the service on the network,
   cut itself off, or turn authentication off). They are changed in the file,
   then the service is restarted.
4. **The token is never shown and never changed from the page.** The page says
   only whether one is set. The API never returns it, in whole or in part.
5. **A value set by the environment or the command line is locked** on the page,
   naming the variable or argument that sets it.
6. **Saving writes `config.yaml`**, changing only the lines of the settings that
   changed and keeping everything else in the file, comments included. A new
   key is added at the end. The new text is parsed before it is written, and
   nothing is written unless every value is valid (the same rules as at
   startup, plus lowest below highest for every range).
7. **Saved changes apply without a restart.** A device change (adapter, name
   filter, device user, simulated interval, device time zone) stops the current
   adapter and connects the new one. Range changes take effect from the next
   reading. The search time zone applies to the next search. Readings already
   stored are kept, and the Devices they point to can still be read.
8. **If `config.yaml` cannot be written** (for example, mounted read-only in a
   container), nothing is saved or applied. The page shows the changes as YAML
   to copy into the file on the host.
9. **Who can save:** with a token set, saving needs the token, like every other
   API call. In demo mode, saving works only while the service listens on a
   loopback address. On any other address the page is read-only.
10. **The rule that a real device needs a token** applies here as at startup:
    without a token, only simulated adapters can be chosen.

## Consequences

- `GET /settings` and `PUT /settings` are new endpoints, protected like the
  rest of the API. They are not FHIR endpoints and do not appear in the
  CapabilityStatement.
- `cli.py` keeps the running adapter, orchestrator and validator chain in one
  place so they can be replaced while the server keeps serving.
- A setting changed on the page lasts across restarts, because it is in
  `config.yaml`. A value the environment sets keeps winning, as before.
- Saving rewrites the file by line. A `config.yaml` written in an unusual
  layout (a key in quotes, a value over several lines) still loads, but a key
  the page cannot find on its own line is added again at the end, where YAML
  takes the last value. The text is checked after the change, so a value that
  would not read back as written is refused instead of saved.
