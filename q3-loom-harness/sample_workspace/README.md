# Acme Billing Sync Service (Sample Local Workspace)

This isolated workspace is the sole directory authorized for the `workspace-ops` plugin.

## Layout
- `src/billing_sync.py`: Webhook ingestion & invoice sync worker.
- `src/config.ini`: Runtime configuration (contains synthetic demo credentials to verify `policy-guard` redaction).
- `reports/`: Output directory for audit reports written by the AI Agent.
