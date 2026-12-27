# Site Visit API

The Site Visit screen is for technicians. A visit appears here after someone assigns a technician on the **Lead** screen or the **Service & Maintenance** screen. The screen is at `/site-visits`. These notes describe the APIs it uses.

Base URL: `/api`

Send the login token on every call:

```http
Authorization: Bearer <token>
```

## When a visit is created

**Lead:** Opportunity assessment has site visit required, a visit date, and one or more assigned employees. Each employee gets one visit.

**Service:** A technician is assigned, and the request needs a site visit, already has a site visit recorded, or has a planned / expected visit date. If an engineer is also assigned, that engineer gets a separate visit.

Removing the assignee, turning the lead site visit off, or cancelling the service request marks the visit `cancelled`.

Existing assignments are picked up the next time the list or stats API is opened.

## Who sees what

- Admin, Manager, and users with leads, service coordinator, or service manager access see every visit.
- A technician sees only visits assigned to their `employee_id`.
- `mine=true` limits the list to the signed-in technician, including for users who can see every visit.

## Endpoints

### List visits

`GET /api/site-visits`

Query:

| Name | Meaning |
| --- | --- |
| `q` | Search visit code, customer, contact, phone, address, technician, source reference |
| `source_type` | `lead` or `service` |
| `status` | `scheduled`, `in_progress`, `done`, `cancelled` |
| `technician` | Employee id. Used only by users who can see every visit |
| `date_from`, `date_to` | Visit date, `YYYY-MM-DD` |
| `mine` | `true` for the signed-in technician's visits |
| `page` | Starts at 1 |
| `page_size` | Default 25, max 200 |

Response:

```json
{
  "items": [ { "id": "...", "visit_code": "SV00001", "status": "scheduled" } ],
  "total": 1,
  "page": 1,
  "page_size": 25
}
```

### Counts for the screen

`GET /api/site-visits/stats`

```json
{
  "total": 4,
  "scheduled": 2,
  "in_progress": 1,
  "done": 1,
  "cancelled": 0,
  "today": 1
}
```

Counts follow the same visibility rule as the list.

### Visit details

`GET /api/site-visits/{id}`

Returns one visit. A technician gets `403` for a visit that is not assigned to them.

Useful fields for the screen:

- `visit_code`, `status`, `visit_date`, `visit_time`
- `source_type` (`lead` or `service`), `source_id`, `source_ref`
- `technician_employee_id`, `technician_name`, `assignee_role` (`technician` or `engineer`)
- `customer_name`, `contact_name`, `phone`, `email`
- `site_address`, `city`, `state`, `pincode`
- `purpose`, `product_name`
- `findings`, `remarks`, `actual_date`, `check_in`, `check_out`, `photos`
- `assigned_by_name`, `assigned_at`

Open the source record with `source_id`:

- Lead: `/viewlead/{source_id}`
- Service: `/service-maintenance/{source_id}`

### Update a visit

`PUT /api/site-visits/{id}`

The assigned technician, or a user who can see every visit, can send:

```json
{
  "status": "in_progress",
  "findings": "What was found on site",
  "remarks": "Optional note",
  "actual_date": "2026-12-28",
  "check_in": "10:00",
  "check_out": "11:30"
}
```

`status` may be `scheduled`, `in_progress`, or `done`. A cancelled visit returns `409`.

When every active visit for a lead is `done`, the lead site visit status becomes `done`. If the lead has no minutes of meeting yet, the findings are saved there.

Service completion on the Service screen stays with the coordinator. Saving findings here does not replace that step.

## Suggested screen flow

1. On login, call `GET /api/site-visits?mine=true` for a technician.
2. Show `GET /api/site-visits/stats` as the counts.
3. Open a row with `GET /api/site-visits/{id}`.
4. Save progress with `PUT /api/site-visits/{id}`.
5. Add the menu item only after these calls are wired. The APIs do not depend on the menu.

## Errors

| Code | Meaning |
| --- | --- |
| `401` | Missing or expired login |
| `403` | Visit belongs to another technician |
| `404` | Visit id was not found |
| `409` | Visit is cancelled |
| `422` | Status or field value is not allowed |
