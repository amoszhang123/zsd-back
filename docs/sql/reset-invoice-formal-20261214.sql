-- One-off data fix (2026-12-14): mark ALL existing invoices as NON-formal.
--
-- Why: is_formal was first shipped with server_default=1 so legacy invoices were
-- treated as formal. That assumption was wrong for this factory: receipts and
-- delivery notes are common, and a wrongly-formal invoice disappears from the
-- "missing formal invoice" list forever.
--
-- After this script, only invoices explicitly ticked "formal invoice" on upload
-- (or switched on later in the UI) are formal. Everything else counts as missing.
--
-- Prerequisite: cost_invoices.is_formal must exist (deploy the backend first).
-- Safe to run more than once.

UPDATE cost_invoices SET is_formal = 0;

-- Verify: expected a single row with is_formal = 0.
SELECT is_formal, COUNT(*) AS cnt FROM cost_invoices GROUP BY is_formal;
