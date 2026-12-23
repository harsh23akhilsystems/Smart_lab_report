# Hospitals, report branding and printing formats

A report can be made for a hospital. Its web page and PDF then carry that hospital's name, logo, lab,
contact details and *verified* accreditation instead of the standard Smart Lab branding. On download the
user chooses the paper: pre-printed letterhead, plain white paper, or a custom format.

Code: `src/app/services/hospitals/` (rules), `src/app/routers/api/v1/hospitals.py` (JSON), `src/app/routers/pages/admin.py`
(`/hospitals` page), templates `report/partials/brand.html`, `report/print_cover.html`,
`report/print_overlay.html`, `partials/print_dialog.html`, scripts `static/js/print_dialog.js` and
`frontend/src/features/hospitals/`.

## Data (MongoDB, one collection per kind)

| Collection | Holds | Key fields |
|---|---|---|
| `hospitals` | One hospital | `slug` (unique), `name`, `address`, `phone`, `email`, `website`, `is_demo`, `created_by` |
| `hospital_labs` | Its laboratory | `hospital_id`, `name`, `address`, `phone`, `email`, `logo_asset_id`, `is_primary` |
| `hospital_branding` | Logo and colour | `hospital_id` (unique), `logo_asset_id`, `brand_color` |
| `hospital_accreditations` | NABL, NABH, ISO, other | `hospital_id`, `kind`, `name`, `certificate_no`, `valid_until`, `certificate_asset_id`, `status`, `verified_by`, `verified_at` |
| `hospital_assets` | Logo and certificate files | `hospital_id`, `kind` (hospital_logo, lab_logo, certificate), `content_type`, `data`, `sha256` |
| `report_templates` | A hospital's preferred printing format | `hospital_id`, `settings` (a `PrintTemplate`), `is_preferred`, `updated_by` |

Changes to existing collections (new fields have defaults, so no migration is needed):

- `users.hospital_ids`: the hospitals a staff member or doctor works for.
- `reports.hospital_id`: the hospital the report was made for. `None` means no hospital: the standard
  branding, exactly as before.
- `reports.branding_snapshot`: the hospital's details copied at generation. A later edit of the hospital
  never changes a report already given out.
- `reports.print_template` and `reports.print_template_at`: the format the report was last downloaded in.

Relationships: a hospital has one branding row, one or more labs, any number of accreditations, assets and
templates (all by `hospital_id`). A report points to one hospital. A user points to many.

## Who may do what

| | Patient | Doctor | Staff | Admin |
|---|---|---|---|---|
| Choose a hospital for a new report | no | no | own hospitals | all |
| See a report | own | own hospitals + reports without a hospital | same as doctor | all |
| Add a hospital (becomes a member) | no | no | yes | yes |
| Edit details, logos, add accreditation, save preferred format | no | no | own hospitals | all |
| Verify or reject accreditation, manage members | no | no | no | yes |

A hospital the user may not use answers **404**, like an unknown one, so IDs cannot be probed. Logos and
certificates are served from `/hospital-assets/{id}` to members only; certificates only to those who may
edit the hospital. In reports, logos are embedded as data URIs and only an asset of the report's own
hospital is used (`service.asset_for`), so one hospital's branding can never appear on another's report.

## Accreditation

- Everything a hospital enters is saved as `SELF_DECLARED`, including the demo data. Nothing is ever
  marked verified automatically.
- Only an admin can set `VERIFIED` (after checking the certificate) or `REJECTED`. Verifying records who
  and when.
- A report prints only accreditation that is `VERIFIED` and not past `valid_until`. This is checked every
  time the report is shown or printed, so expiry or rejection also removes it from older reports.
- The report shows it under the hospital name: `NABL Accredited | Certificate No: ABC123`.
- Screens show "Verified" or "Self-declared, not verified".

## Uploads

Logos must be PNG or JPEG, at most 2 MB and 25 megapixels. They are decoded and re-encoded as PNG (at most
800 px), so no SVG, script, metadata or trailing data is kept. Certificates may be PDF, PNG or JPEG, at most
5 MB; images are re-encoded the same way. The type is read from the content, not the file name. Lab report
uploads are still never stored.

## Printing formats (`print_template.py`)

One validated model, `PrintTemplate`. All sizes are in millimetres and bounded.

| Field | Letterhead (A) | Plain (B) | Custom (C) |
|---|---|---|---|
| Show hospital logo / name / lab name / accreditation / contact | all off, cannot be turned on | all on, cannot be turned off | each a switch |
| Show lab logo | off | off | switch |
| First page | white title page inside the margins | coloured cover | coloured, white or none |
| Back page | none | yes | switch (coloured cover only) |
| Top blank space `top_mm` | 45 (5–90) | 7 | 5–90 |
| Bottom blank space `bottom_mm` | 25 (5–60) | 6 | 5–60 |
| Side margin `side_mm` | 14 (8–30) | 14 (8–30) | 8–30 |
| Logo height, alignment | n/a | 12 mm, left | 8–30 mm; left, centre or right |
| Header and footer line | optional | optional | optional |

`layout()` turns a template into page margins: the running header sits just below the blank top area and
the body starts below it, so nothing ever prints on a pre-printed header or footer. Without a hospital the
plain format gives the old 22 mm / 18 mm margins.

## Pipeline

1. Upload screen: staff and admins pick the hospital (searchable cards) or add one. The choice goes in
   `hospitalId` (quick report, wizard, LIS, sample report). Without a choice: the user's only hospital,
   otherwise none.
2. The existing extraction, rules and AI consultation run unchanged.
3. `generate_report` copies the hospital's details into `branding_snapshot`.
4. The report page shows the branding. **Download** opens "Choose your report printing format".
5. **Preview** builds the real PDF, keeps it in memory for 5 minutes (per user, report, format and
   language) and shows the first four pages as images. **Download** gets a signed 5-minute link carrying
   the format and serves the same PDF. "Save as this hospital's default format" stores the format in
   `report_templates`. The plain link `/report/{id}/download` (no JavaScript) uses that default.

## API (`/api/v1`, standard envelope)

| Method and path | Role | Purpose |
|---|---|---|
| `GET /hospitals` | any | Hospitals the user may use, and whether they may add one |
| `POST /hospitals` (multipart) | staff, admin | Add a hospital: details, `hospitalLogo`, `labLogo`, `accreditations` (JSON), `certificate0`–`certificate4`, `noAccreditation` |
| `GET /hospitals/{id}` | staff, doctor, admin | One hospital |
| `PUT /hospitals/{id}` | staff, admin | Edit details |
| `POST /hospitals/{id}/logo` | staff, admin | New hospital or lab logo |
| `POST /hospitals/{id}/accreditations` | staff, admin | Add a certification (self-declared) |
| `POST /hospitals/{id}/accreditations/{accId}/status` | admin | Verify or reject |
| `GET`, `PUT /hospitals/{id}/print-template` | read: members; write: staff, admin | The hospital's preferred format |
| `POST /reports/{id}/print-preview` | who can see the report | PDF preview images and page count |
| `POST /reports/{id}/print-link` | who can see the report | Signed download link for a format |

## Demo hospitals

Ten fictional hospitals (`hospitals/demo.py`) are created by `make seed`, and on start-up when
`DEMO_MODE=true` and `APP_ENV=development`. The local staff and doctor users become members. Names are
invented; phone numbers use a 0000 exchange; email and web addresses use `.example`; certificate numbers
start with `DEMO-`; logos are drawn monograms. Their accreditation is self-declared and does not print
until an admin verifies it.

## Organization database

Hospitals live only in this app's own database (`smart_lab_report`). The organization LIS connection stays
read-only and is never written to.
