# Aegis audit export to AWS

The college demo stores its response audit locally. This follow-up prepares a minimal JSON object for an approved private S3 bucket. The object retains the application, synthetic run and incident IDs, evidence links, timestamps and five response transitions. It contains no raw logs, model explanations, reviewer identifiers, action parameters or credentials.

## Stage and inspect the record

From the newer `aegis-ai` folder, use the two sanitized fixture reports under `docs/final`. The exporter accepts a persisted synthetic incident with a complete, approved and simulated response. Use a new output filename for each export. The script verifies that all evidence belongs to the synthetic run and refuses an existing output file.

```powershell
$auditFile = '.lab-runtime/audit-field-supply.json'
node scripts/export-cloud-audit.mjs docs/final/report-fallback-aegis-demo-store.json $auditFile
if ($LASTEXITCODE -ne 0) { throw 'Audit staging failed' }
$audit = Get-Content -Raw -LiteralPath $auditFile | ConvertFrom-Json
$audit.response_audit | Format-Table
```

## Upload and verify readback

Use an approved existing private bucket and an AWS CLI profile permitted to put and retrieve objects under its audit prefix. Run the commands below only after replacing the two placeholders. The object key is based on the incident ID. The conditional write protects a previous audit record at the same key.

```powershell
$bucket = '<approved-private-bucket>'
$profile = '<approved-aws-profile>'
$key = "aegis/audit/$($audit.incident_id).json"
aws --profile $profile s3api put-object --bucket $bucket --key $key --body $auditFile --content-type application/json --if-none-match '*'
if ($LASTEXITCODE -ne 0) { throw 'S3 audit write failed' }
$readback = New-TemporaryFile
try {
    aws --profile $profile s3api get-object --bucket $bucket --key $key $readback.FullName
    if ($LASTEXITCODE -ne 0) { throw 'S3 audit readback failed' }
    if ((Get-FileHash -LiteralPath $auditFile).Hash -ne (Get-FileHash -LiteralPath $readback.FullName).Hash) {
        throw 'S3 audit readback differs from the staged file'
    }
} finally {
    Remove-Item -LiteralPath $readback.FullName
}
```

If a conditional upload returns HTTP 412, the object already exists. Verify the existing object with the same readback procedure to confirm the repeat upload refers to identical evidence.

[AWS PutObject](https://docs.aws.amazon.com/cli/latest/reference/s3api/put-object.html) · [AWS GetObject](https://docs.aws.amazon.com/cli/latest/reference/s3api/get-object.html)

