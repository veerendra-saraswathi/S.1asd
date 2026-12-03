# Interface Requirements Specification: Inspection Report Portal

| ID | Requirement |
|---|---|
| IRS-API-001 | The portal shall accept report uploads as multipart HTTP POST to /api/v1/reports, each photograph at most 25 MB. |
| IRS-SSO-001 | The portal shall authenticate users with OpenID Connect against the company's identity provider. |
| IRS-EXP-001 | The portal shall export an approved report as a PDF/A file. |
