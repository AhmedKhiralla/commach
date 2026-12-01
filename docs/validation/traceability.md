# ComMach — user requirements and traceability

Generated from `backend/validation/catalogue.py`. Each requirement is verified by the automated OQ test
cases listed; `python -m validation.run_oq` executes them and prints the signed-off-ready OQ report.

| Requirement | Area | Description | Part 11 / Annex 11 | OQ test cases |
|---|---|---|---|---|
| URS-SEC-01 | Security | Each company's data is isolated from every other company, in the application and in the database. | 11.10(d); Annex 11 §12 | OQ-004 `test_tenant_isolation`, OQ-005 `test_rls_enforced_in_database`, OQ-029 `test_other_company_cannot_see_assets` |
| URS-SEC-02 | Security | Users sign in with a unique e-mail and password; a temporary password must be changed at first sign-in. | 11.300(a), 11.300(b) | OQ-002 `test_first_password_change_is_enforced` |
| URS-SEC-03 | Security | Passwords meet the company policy and cannot reuse recent passwords. | 11.300(b) | OQ-003 `test_password_policy_and_history` |
| URS-SEC-04 | Security | Accounts lock after repeated failed sign-ins; deactivation and sign-out end the sessions at once. | 11.300(d); 11.10(d) | OQ-009 `test_lockout_after_failed_attempts`, OQ-010 `test_disabled_user_session_revoked`, OQ-015 `test_logout_revokes_session` |
| URS-SEC-05 | Security | Access is by role and site; the last company administrator cannot be removed; the platform owner cannot act inside a company. | 11.10(d), 11.10(g) | OQ-008 `test_user_roles_and_reset`, OQ-011 `test_last_admin_protected`, OQ-014 `test_platform_admin_cannot_use_company_endpoints` |
| URS-SEC-06 | Security | Requests from other web sites are refused (cross-site request forgery). | 11.10(d) | OQ-001 `test_csrf_header_required` |
| URS-AUD-01 | Audit trail | Every create, change and deletion is recorded with who, when, and the old and new values; a reason is required for changes to the register. | 11.10(e); Annex 11 §9 | OQ-007 `test_audit_records_old_and_new_values`, OQ-018 `test_hierarchy_rules` |
| URS-CFG-01 | Configuration | Company settings (features, terminology, AI provider and limits, security policy) are validated before they are saved. | Annex 11 §4 | OQ-013 `test_settings_roundtrip` |
| URS-AUD-02 | Audit trail | The audit trail cannot be changed or deleted, and tampering is detectable. | 11.10(e); Annex 11 §9 | OQ-006 `test_audit_trail_is_append_only`, OQ-016 `test_audit_trail_hash_chain` |
| URS-AUD-03 | Audit trail | The audit trail can be reviewed and exported; exports are themselves recorded. | 11.10(b), 11.10(e) | OQ-012 `test_audit_export_logs_event` |
| URS-SIG-01 | E-signatures | Status changes, approvals and completions are signed with e-mail and password, show the signer, time and meaning, and are linked to the record. | 11.50, 11.70, 11.200(a) | OQ-021 `test_status_needs_signature_and_role`, OQ-035 `test_templates_approval_and_versions`, OQ-036 `test_schedules_and_internal_calibration`, OQ-062 `test_block_designer_draft_approve_version` |
| URS-SIG-02 | E-signatures | Four eyes: reviews and second approvals are signed by a different person with the right role. | 11.10(g) | OQ-044 `test_plan_approval_releases_work`, OQ-059 `test_reschedule_with_approval` |
| URS-REG-01 | Asset register | Optional hierarchy group → site → building → area → room, production lines and departments, with consistency rules. | Annex 11 §4 | OQ-018 `test_hierarchy_rules`, OQ-022 `test_tree_counts` |
| URS-REG-02 | Asset register | Assets of every kind (machines, equipment, instruments, tools, gauges, sensors) with classes, components and vendors. | — | OQ-017 `test_default_classes_seeded`, OQ-020 `test_asset_create_and_components`, OQ-019 `test_vendor_with_contacts` |
| URS-REG-03 | Asset register | Asset statuses change only along allowed paths, by authorised roles, with a signature and a reason. | 11.10(f), 11.10(g) | OQ-021 `test_status_needs_signature_and_role` |
| URS-REG-04 | Asset register | Files are attached to assets; the AI reads nameplates and existing registers as suggestions that a person reviews once and accepts or corrects. | 11.10(c); Annex 11 §5 | OQ-023 `test_files_and_nameplate_ai`, OQ-024 `test_import_customer_sheet_with_ai`, OQ-025 `test_own_register_maps_every_word`, OQ-026 `test_ai_leaving_out_required_columns_is_covered`, OQ-027 `test_duplicate_code_names_the_other_row`, OQ-032 `test_model_fallback` |
| URS-REG-05 | Asset register | Excel template and export, and QR labels. | — | OQ-028 `test_template_export_and_labels` |
| URS-REG-06 | Asset register | A demonstration plant can be loaded once per company. | — | OQ-031 `test_sample_data`, OQ-033 `test_demo_loads_next_to_own_records` |
| URS-CAL-01 | Calibration | Tolerance windows by frequency band, with asymmetric limits, overridable per schedule. | — | OQ-034 `test_tolerance_settings` |
| URS-CAL-02 | Calibration | Calibration templates (points, limits, standards) are approved and versioned. | 11.10(k) | OQ-035 `test_templates_approval_and_versions` |
| URS-CAL-03 | Calibration | Floating and fixed schedules create tasks; results give the verdict; completion is signed and the next task is created. | 11.10(f) | OQ-036 `test_schedules_and_internal_calibration` |
| URS-CAL-04 | Calibration | Out-of-tolerance results quarantine the instrument and open an impact assessment and, by company rule, a linked deviation closed only after the impact assessment is approved. | — | OQ-037 `test_oot_adjusted_and_fail` |
| URS-CAL-05 | Calibration | External vendors: send, return, certificate; the certificate AI proposes readings that a person checks. | Annex 11 §5 | OQ-039 `test_external_vendor_with_certificate_ai`, OQ-040 `test_convert_unit`, OQ-041 `test_uncertainty_ratio_and_unit_mixups` |
| URS-CAL-07 | Calibration | Each instrument has a versioned risk assessment (severity x occurrence x detectability) justifying its GMP criticality, calibration interval and critical parameters; QA approves it with an electronic signature; approved versions are frozen; assessments are flagged for review when due, after an out-of-tolerance result, or when the register or schedule no longer match. | 11.10(e), 11.50, 11.70; Annex 11 §1, §5; ICH Q9 | OQ-050 `test_scoring_rules`, OQ-051 `test_draft_review_approve_and_version`, OQ-052 `test_ai_draft_and_review_flags`, OQ-038 `test_impact_ai_uses_risk_assessment` |
| URS-QL-01 | Qualification | Utilities and cleanrooms are requalified periodically to versioned, QA-approved protocols: tests per system, room, terminal filter, equipment and point of use, with acceptance criteria fixed, by room grade (EU GMP Annex 1) or from room design data, and ISO 14644-1 sampling locations from the room area. | 11.10(a), 11.10(e), 11.50; Annex 11 §4, §9; Annex 15; Annex 1 §4.25–4.36 | OQ-047 `test_rules`, OQ-048 `test_requalification_flow`, OQ-049 `test_demo_and_add_on` |
| URS-QL-02 | Qualification | Requalification of systems serving grade A/B rooms is planned at least every 6 months and C/D every 12 (Annex 1 §4.31); tasks are released by the approved plan; results are evaluated per location, completed with an electronic signature and frozen; a failure opens an impact assessment and a deviation. | 11.10(e), 11.10(f), 11.50, 11.70; Annex 1 §4.31 | OQ-048 `test_requalification_flow` |
| URS-CAL-06 | Calibration | Overdue work is counted; tasks can be cancelled and schedules ended. | — | OQ-042 `test_cancel_overdue_and_counts` |
| URS-PM-01 | Maintenance | PM checklists and a working calendar (weekends, closures) for due dates. | — | OQ-043 `test_pm_template_and_calendar` |
| URS-PM-02 | Maintenance | Annual plans are reviewed and approved before work is released; plans print as PDF. | 11.10(f) | OQ-044 `test_plan_approval_releases_work`, OQ-045 `test_plan_pdf` |
| URS-PM-03 | Maintenance | The AI drafts checklists from equipment manuals for a person to approve. | Annex 11 §5 | OQ-046 `test_manual_ai_drafts_checklists`, OQ-054 `test_manual_equipment_mismatch_is_flagged`, OQ-053 `test_printed_page_numbers` |
| URS-NOT-01 | Notifications | Reminders, escalation by level with deviations, daily e-mail summary. | — | OQ-055 `test_escalation_deviation_and_digest`, OQ-056 `test_todo_and_notify_settings`, OQ-057 `test_deviation_ready_when_work_done` |
| URS-NOT-02 | Notifications | A private, revocable calendar feed for Google Calendar or Outlook. | — | OQ-058 `test_calendar_feed` |
| URS-NOT-03 | Notifications | Rescheduling only with supervisor (and QA beyond the window) approval. | 11.10(f) | OQ-059 `test_reschedule_with_approval` |
| URS-NOT-04 | Notifications | Delegation for leave and handover of a leaving user's work. | — | OQ-060 `test_delegation_and_handover` |
| URS-FRM-01 | Forms | Company forms (block designer or Word template) are approved and versioned as controlled documents. | 11.10(k) | OQ-062 `test_block_designer_draft_approve_version`, OQ-063 `test_word_template_merge` |
| URS-FRM-02 | Forms | Every print is a numbered controlled copy, logged with its checksum. | 11.10(b), 11.10(e) | OQ-061 `test_print_controlled_copies` |
| URS-ANA-01 | Analysis | Results analysis, drift with projected limit crossing, and interval recommendations. | — | OQ-064 `test_kpis_drift_and_intervals` |
| URS-ANA-02 | Analysis | Run-hours triggers: work falls due after N run-hours or at its date, whichever is first. | — | OQ-065 `test_run_hours_trigger` |
| URS-INT-01 | Integration | Connected apps (Complanning) read the register and events, and send the production plan and run-hours, with a revocable key. | 11.10(d) | OQ-030 `test_integration_api`, OQ-066 `test_complanning_connection` |
| URS-OPS-01 | Operation | After each deployment the platform owner can check the database, migrations, row-level security, audit-chain integrity, stored files, e-mail, AI, scheduler and settings. | 11.10(a), 11.10(c); Annex 11 §11 | OQ-067 `test_system_check` |
| URS-AI-01 | AI assistant | Ask ComMach answers from read-only look-ups run with the user's own access, and logs every question. | Annex 11 §5 | OQ-068 `test_assistant` |

## OQ test cases

| ID | Test | Objective | Acceptance criterion |
|---|---|---|---|
| OQ-001 | `test_csrf_header_required` | A state-changing request without the application header is refused. | HTTP 403. |
| OQ-002 | `test_first_password_change_is_enforced` | A new user must change the temporary password before anything else. | Other calls are refused until the password is changed. |
| OQ-003 | `test_password_policy_and_history` | Weak and recently used passwords are refused. | HTTP 422 for each; a compliant password is accepted. |
| OQ-004 | `test_tenant_isolation` | A user of one company cannot read or change another company's records. | Not found / forbidden for every attempt. |
| OQ-005 | `test_rls_enforced_in_database` | Row-level security in PostgreSQL hides other companies' rows even to a direct query in the application role. | Zero foreign rows returned. |
| OQ-006 | `test_audit_trail_is_append_only` | UPDATE and DELETE on the audit log are refused by the database. | Database error for each attempt. |
| OQ-007 | `test_audit_records_old_and_new_values` | A change stores the old and new values and the user; password hashes never appear in the audit trail. | Audit entry with old/new values and user name; no password hash. |
| OQ-008 | `test_user_roles_and_reset` | Roles are granted per site; users without the administrator role cannot manage users. | Role applied; HTTP 403 for a non-administrator. |
| OQ-009 | `test_lockout_after_failed_attempts` | Repeated wrong passwords lock the account until an administrator unlocks it. | HTTP 423 after five failures, also with the right password; unlock restores access; lock audited. |
| OQ-010 | `test_disabled_user_session_revoked` | Deactivating a user ends their open session. | Next request with the old session is refused. |
| OQ-011 | `test_last_admin_protected` | The last company administrator cannot be removed. | HTTP 422. |
| OQ-012 | `test_audit_export_logs_event` | Exporting the audit trail is itself recorded. | EXPORT entry with filters and row count. |
| OQ-013 | `test_settings_roundtrip` | Features, terminology, AI and security settings are saved and read back; invalid values are refused. | Values read back equal; HTTP 422 for an unconfigured AI provider and an invalid timeout. |
| OQ-014 | `test_platform_admin_cannot_use_company_endpoints` | The platform owner cannot act inside a company. | HTTP 403. |
| OQ-015 | `test_logout_revokes_session` | Signing out ends the session on the server. | Old session cookie refused. |
| OQ-016 | `test_audit_trail_hash_chain` | Each audit entry is chained by hash to the previous one; the integrity check verifies the chain. | Integrity check reports the chain intact. |
| OQ-017 | `test_default_classes_seeded` | A new company receives the standard asset classes. | Expected classes present. |
| OQ-018 | `test_hierarchy_rules` | Locations nest in the allowed order; technicians cannot change the register; a rename needs a reason for change. | HTTP 422 for invalid nesting and a missing reason; HTTP 403 for a technician. |
| OQ-019 | `test_vendor_with_contacts` | Vendors with accreditation and contacts are saved. | Vendor and contacts read back. |
| OQ-020 | `test_asset_create_and_components` | Assets and their components are created and linked. | Parent/child links read back. |
| OQ-021 | `test_status_needs_signature_and_role` | A status change needs the right role, the signer's own password and an allowed path; each asset gets its own signature linked by hash. | Refused for the wrong role or password; signature with meaning, statement and 64-character record hash. |
| OQ-022 | `test_tree_counts` | The location tree shows the right number of assets per node. | Counts match. |
| OQ-023 | `test_files_and_nameplate_ai` | A nameplate photo is uploaded; the AI suggestion is corrected by the person and accepted once. | Suggestion accepted with the changed field recorded; a second review refused (HTTP 409); audited. |
| OQ-024 | `test_import_customer_sheet_with_ai` | A customer's own Excel register is mapped by the AI and imported after review. | Rows imported; unknown values reported. |
| OQ-025 | `test_own_register_maps_every_word` | A register in the plant's own layout (title rows, own headings, own type, status and impact words) is read; every type, status and impact word gets a proposed mapping; all rows import. | Header row 5 found; every type mapped to a class; statuses and impacts mapped; 30 of 30 rows imported. |
| OQ-026 | `test_ai_leaving_out_required_columns_is_covered` | When the AI does not map the asset code or class column, plainly named headers still map them. | Equipment Group mapped to class and the equipment number to code; 30 of 30 rows ready. |
| OQ-027 | `test_duplicate_code_names_the_other_row` | A code repeated in the sheet blocks the import and the message names the row that already has it. | One row in error naming row 2; import refused (HTTP 422). |
| OQ-028 | `test_template_export_and_labels` | The Excel template, register export and QR label PDF are produced. | Valid XLSX and PDF files. |
| OQ-029 | `test_other_company_cannot_see_assets` | Assets of another company are invisible. | Not found. |
| OQ-030 | `test_integration_api` | A connected-app key reads assets and status-change events and stops working when revoked. | Events present; HTTP 401 after revocation. |
| OQ-031 | `test_sample_data` | The demo plant loads once with its register, work, plans and history. | Counts as expected; a second load refused (HTTP 409). |
| OQ-032 | `test_model_fallback` | If the configured AI model does not exist for the account, a known alternative is used. | Answer received from the fallback model. |
| OQ-033 | `test_demo_loads_next_to_own_records` | The demo plant loads into a company that already has its own site, asset, templates with the demo's codes and numbered tasks. | Demo loaded (HTTP 200); the company's own task still listed; no duplicate codes or numbers. |
| OQ-034 | `test_tolerance_settings` | Tolerance bands and asymmetric windows are applied to due dates. | Windows computed as configured. |
| OQ-035 | `test_templates_approval_and_versions` | A calibration template is approved with a signature and versioned; approved versions are frozen. | Approved version cannot change; new version supersedes. |
| OQ-036 | `test_schedules_and_internal_calibration` | A schedule creates the task; readings give the verdict; signed completion creates the next task. | Verdict pass; next due date per floating rule. |
| OQ-037 | `test_oot_adjusted_and_fail` | Out-of-tolerance results give adjusted or fail; fail quarantines the asset; each opens an impact assessment and, by the company rule, a linked deviation. | Asset quarantined; impact assessment and deviation created; the deviation cannot be closed before the impact assessment is approved. |
| OQ-038 | `test_impact_ai_uses_risk_assessment` | The impact assessment links the instrument's approved risk assessment and deviation, and its AI draft uses the risk assessment. | Links shown; the AI prompt contains the risk assessment's uses, effect and critical parameters. |
| OQ-039 | `test_external_vendor_with_certificate_ai` | External calibration: send to vendor, certificate read by AI, checked and completed. | Readings mapped; checks reported; completion signed. |
| OQ-040 | `test_convert_unit` | Readings, errors and uncertainties printed in different units are converted to the point's unit (mass, pressure, length, temperature, time, volume). | Conversions exact; incompatible or unknown units refused. |
| OQ-041 | `test_uncertainty_ratio_and_unit_mixups` | The test uncertainty ratio is computed in the point's unit; a ratio far below 1 is reported as a probable unit mix-up, not as a low ratio. | 5:1 OK; 3.3:1 warned as low; 0.06 g against ±0.2 mg warned as a unit problem. |
| OQ-042 | `test_cancel_overdue_and_counts` | Overdue work is counted on lists and sites; a cancelled task creates the next one; an ended schedule stops. | Counts match; next task created; schedule inactive. |
| OQ-043 | `test_pm_template_and_calendar` | PM checklists are approved; due dates move off weekends and closures. | Due dates on working days. |
| OQ-044 | `test_plan_approval_releases_work` | The annual plan is reviewed and approved by two different people before tasks can start. | Work refused before approval; allowed after; same person refused twice. |
| OQ-045 | `test_plan_pdf` | The annual plan prints as a PDF. | Valid PDF with the plan rows. |
| OQ-046 | `test_manual_ai_drafts_checklists` | The AI drafts PM checklists from a manual; a person creates the checklist from the draft. | Draft groups, items and spare parts; checklist created. |
| OQ-047 | `test_rules` | Qualification rules: ISO 14644-1 location count, Annex 1 particle limits by grade and occupancy state, design-based and relative criteria, evidence, verdict. | Every boundary (area 2/32/33/1000/2000 m², grade B at rest and in operation, ±10 % of design, missing video) gives the documented result. |
| OQ-048 | `test_requalification_flow` | A protocol is loaded from the library, edited, approved and frozen; rooms and filters are defined; the 6-month Annex 1 limit is enforced; the plan releases the task; the grid is filled, a failing location fails the requalification and opens an impact assessment and a deviation. | All steps as expected; record frozen after the signature. |
| OQ-049 | `test_demo_and_add_on` | The qualification demo loads with the plant or later onto it once; LAF filters stay with their unit; class roles are editable. | Protocols approved, rooms, filters, points of use, schedules, history and an open task ready to complete; second load refused. |
| OQ-050 | `test_scoring_rules` | The proposed criticality and interval follow the documented rules; occurrence follows the history; review flags are raised. | Every boundary case (severity 5, RPN 48 and 18, occurrence 4 halving, non-GMP) gives the documented result. |
| OQ-051 | `test_draft_review_approve_and_version` | A risk assessment is drafted from the template, completed, approved by QA with a signature, frozen, revised and printed. | Only authors edit; incomplete or unjustified assessments cannot be approved; only QA signs; asset criticality set; frozen in the database; v2 supersedes v1; PDF report. |
| OQ-052 | `test_ai_draft_and_review_flags` | The AI drafts a risk assessment a person accepts or corrects, and approved assessments needing review are flagged. | AI result stored and its acceptance recorded with changed fields; occurrence raised to what the history supports; demo flags shown. |
| OQ-053 | `test_printed_page_numbers` | Checklist items cite the page number printed on the manual, read by ComMach from the page itself. | 'Page 42', 'Page 9-3 of 20' and a closing number are found; none when absent. |
| OQ-054 | `test_manual_equipment_mismatch_is_flagged` | A manual for another maker or model than the asset is flagged for the reviewer, whatever the AI says. | Mismatch text names both; same equipment in other spelling not flagged. |
| OQ-055 | `test_escalation_deviation_and_digest` | Escalation levels 1–3 notify the right people; level 3 opens a deviation; the daily summary is e-mailed. | Notifications, deviation and e-mails as expected. |
| OQ-056 | `test_todo_and_notify_settings` | My tasks shows each user's overdue, soon and to-accept work; e-mail preferences are saved. | Lists per user as expected; preferences read back. |
| OQ-057 | `test_deviation_ready_when_work_done` | When the late work behind an open deviation is completed, QA approvers are notified at once (in the app and by e-mail) that it can be closed. | Notification linking the deviation with the result; My tasks marks it ready to close; e-mail queued. |
| OQ-058 | `test_calendar_feed` | The private calendar feed lists the user's tasks without a session; a revoked address stops working. | Valid ICS with the user's tasks; HTTP 404 after revocation. |
| OQ-059 | `test_reschedule_with_approval` | Reschedules need the supervisor, and QA beyond the window; the requester cannot approve. | Due date changes only after the required approvals. |
| OQ-060 | `test_delegation_and_handover` | A delegate works the tasks without gaining signing authority; handover moves open work. | Tasks visible to delegate; signature still checks roles; handover counts. |
| OQ-061 | `test_print_controlled_copies` | Printing a record gives a numbered controlled copy with the form version; the issue log cannot be changed. | Copy number, PDF text and immutable log. |
| OQ-062 | `test_block_designer_draft_approve_version` | A designed form is drafted, previewed with a DRAFT mark, approved with a signature, frozen and versioned. | Approved form cannot change; default follows the new version. |
| OQ-063 | `test_word_template_merge` | A Word template is merged with record data; unknown merge fields block approval. | Merged DOCX without placeholders; approval refused with the unknown fields. |
| OQ-064 | `test_kpis_drift_and_intervals` | Results analysis, drift series and interval recommendations are computed from the records. | Rates consistent; recommendations with reasons. |
| OQ-065 | `test_run_hours_trigger` | Meter readings bring forward work whose run-hours are used up; readings cannot go down or be changed. | Task due by run-hours; lower reading refused; UPDATE refused. |
| OQ-066 | `test_complanning_connection` | Planned windows go out as events; the production plan and run-hours come in; PM shows the free slot. | Events present; plan stored; slot suggested; stale readings skipped. |
| OQ-067 | `test_system_check` | The system check reports database, migrations, row security, audit chain and stored files as OK, and reports what is not configured; only the platform owner can run it. | Core checks OK; scheduler and e-mail reported as warnings on the test server; HTTP 403 for a company administrator. |
| OQ-068 | `test_assistant` | Ask ComMach runs read-only look-ups with the user's access, answers with links and logs the question. | Answer with links; question log cannot be deleted. |
