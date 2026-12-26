# สัญญา API: ระบบจองตรวจสุขภาพ (ใช้ร่วมกันระหว่าง backend และ frontend)

ไฟล์นี้คือข้อตกลงระหว่างสองฝั่ง **ต้นฉบับอยู่ที่ repo ฝั่ง backend** (`specs/checkup_api.md`) สำเนาสำหรับ frontend อยู่ที่ `web/docs/API.md`
ถ้าจะเปลี่ยนรูปแบบข้อมูล ให้แก้ไฟล์นี้ก่อน แจ้งอีกฝั่ง แล้วค่อยแก้โค้ด (backend: `app/checkup/api.py`, frontend: `src/api.js` และหน้าที่เรียก)

## ข้อตกลงทั่วไป
- ทุก path ขึ้นต้นด้วย `/api` ส่งและรับ JSON (ยกเว้นอัปโหลด/รูปใบนัด)
- วันที่ `"YYYY-MM-DD"` · วันเวลา `"YYYY-MM-DDTHH:MM[:SS]"` เป็น**เวลาไทย ไม่มี timezone**
- ช่วงเวลา: `"AM"` (เช้า) | `"PM"` (บ่าย) · สถานะนัด: `"pending_staff"` | `"confirmed"` | `"canceled"`
- ข้อผิดพลาด: HTTP 4xx พร้อม `{"detail": {"code": "<รหัส>", "message": "<ข้อความไทยพร้อมแสดงผู้ใช้>"}}`
  frontend แสดง `message` ได้เลย และใช้ `code` ตัดสินพฤติกรรม

### ตัวตน
| ฝั่ง | วิธี | หมายเหตุ |
|---|---|---|
| ผู้ป่วย | header `X-Line-User-Id: <id 8–100 ตัวอักษร>` | **ชั่วคราว**: frontend สุ่ม id เก็บใน `localStorage` เมื่อเชื่อม LIFF ต้องเปลี่ยนเป็น ID token ที่ backend ตรวจได้ |
| เจ้าหน้าที่ | cookie `session_id` (httponly, samesite=lax, อายุ 8 ชม. ต่ออายุทุกคำขอ) | ได้จาก `POST /admin/login`; frontend ต้องเรียกแบบส่ง cookie (same origin) |

### รหัสข้อผิดพลาด
| code | HTTP | ความหมาย |
|---|---|---|
| `no_identity` | 401 | ไม่มี header ตัวตนผู้ป่วย |
| `no_consent` | 403 | ยังไม่ได้ยินยอม (ต้องเรียก `POST /consent` ก่อน `POST /register`) |
| `not_registered` | 403 | ยังไม่ได้กรอกข้อมูลตัวตน (HN หรือ ชื่อ/เบอร์/เลขบัตร) |
| `bad_input` | 400 | ข้อมูลไม่ถูกต้อง (`message` บอกว่าช่องไหน) |
| `bad_token` | 400 | รหัสสุ่มคัดกรองไม่ถูกต้อง |
| `already_booked` | 409 | มีนัดบริการนี้อยู่แล้ว ต้องยกเลิกก่อน |
| `bad_session` | 400 | ช่วงเวลาไม่ใช่ AM/PM |
| `fasting_am_only` | 400 | ต้องงดอาหาร เลือกได้แค่ช่วงเช้า |
| `day_not_bookable` | 400 | วันนั้นจองไม่ได้ (เร็วเกินไป วันหยุด หรือปิด) |
| `full` | 409 | ช่วงนั้นเต็มแล้ว |
| `no_hold` | 400 | ยังไม่ได้เลือกวัน/ช่วง (หรือที่กันไว้ถูกคนอื่นใช้ไปแล้ว) |
| `hold_expired_full` | 409 | เกินเวลากันที่นั่งและช่วงนั้นเต็มแล้ว |
| `confirm_in_progress` | 409 | กดยืนยันซ้ำขณะที่การกดครั้งแรกยังทำงานอยู่ (รอแล้วเรียก `GET /my/booking`) |
| `no_booking` / `not_found` | 404 | ไม่พบนัด |
| `too_late` | 409 | ถึงเวลานัดแล้ว ยกเลิกไม่ได้ |
| `bad_reason` | 400 | รหัสเหตุผลยกเลิกไม่ถูกต้อง |
| `no_slip` | 404 | ยังไม่มีใบนัด |
| `not_logged_in` / `bad_login` | 401 | เจ้าหน้าที่ยังไม่เข้าสู่ระบบ / ชื่อหรือรหัสผ่านผิด |
| `not_pending` | 409 | นัดไม่ได้อยู่ในสถานะรอเจ้าหน้าที่ |

## รูปข้อมูลที่ใช้ซ้ำ
```jsonc
// Package
{ "code": "PKG_30_39", "name": "โปรแกรมตรวจสุขภาพ อายุ 30–39 ปี", "price": 1250,   // price อาจเป็น null
  "is_addon": false, "needs_blood": true, "requires_fasting": true,
  "items": [ { "code": "FBS", "name": "น้ำตาลในเลือด (FBS)" } ] }

// Booking (มุมมองผู้ป่วย)
{ "id": "…", "date": "2026-12-14", "session": "AM", "session_start": "08:30", "status": "pending_staff",
  "packages": ["โปรแกรมตรวจสุขภาพ อายุ 30–39 ปี"], "items": [ { "code": "FBS", "name": "…" } ],
  "without_package": false,   // true = จองโดยไม่เลือกแพ็กเกจ (packages, items ว่าง) เจ้าหน้าที่เลือกให้ในวันตรวจ
  "needs_blood": true, "needs_fasting": true,
  "notes": ["งดน้ำงดอาหารตั้งแต่ 23:00 น. ของคืนก่อนวันตรวจ", "มีการเจาะเลือด"],   // ข้อความเตรียมตัว พร้อมแสดง
  "has_slip": false, "can_cancel": true, "created_at": "2026-12-10T09:09" }

// AdminBooking = Booking + ช่องต่อไปนี้
{ "patient": { "display_name": "…",            // ชื่อ-นามสกุล หรือ "HN 6812345" ถ้าผู้ป่วยให้แค่ HN
               "identity_method": "id_card",   // "hn" | "id_card"
               "full_name": "…", "phone": "08…", "hn": null,        // ผู้ป่วยแบบ HN: full_name/phone/national_id เป็น null
               "national_id": "xxxxxxxxx0708" },                    // เต็ม 13 หลักเฉพาะ GET /admin/bookings/{id}
  "medhis_keyed_at": null, "slip_sent_at": null, "canceled_at": null, "medhis_canceled_at": null,
  "cancel_reason": null,            // ป้ายภาษาไทยของเหตุผล หรือ null
  "cancel_hours_before": null, "wants_reschedule": null, "medhis_cancel_needed": false }
```

## ผู้ป่วย
ลำดับ (2026-12-10): **คัดกรองก่อน** (Quick Reply → `POST /screening/session` → เว็บคัดกรอง) แล้วจึงเปิด mini app จาก Rich Menu
ครั้งแรก mini app ขอ consent (`POST /consent`) แล้วขอข้อมูลตัวตน (`POST /register`: HN ก่อน ถ้าไม่มีจึงเป็นชื่อ เบอร์โทร เลขบัตร)
frontend ตัดสินหน้าจอจาก `GET /me`: `consented=false` → หน้ายินยอม · `registered=false` → หน้าข้อมูลตัวตน · นอกนั้น → หน้าแพ็กเกจ/นัด
เส้นทาง `/my/*` และ `/booking/*` ต้องลงทะเบียนแล้ว (ไม่งั้น `not_registered`)

| Method + path | Body | ตอบ (200) |
|---|---|---|
| `GET /health` | – | `{status, db_mode: "mongo"\|"memory", time}` (ไม่ต้องมีตัวตน) |
| `GET /me` | – | `{consented, registered, display_name\|null, has_packages, has_booking}` |
| `POST /screening/session` | – | `{screening_token}` — Quick Reply "แบบคัดกรองสุขภาพ" **ไม่ต้องยินยอมหรือลงทะเบียนก่อน** ต้องมีแค่ header ตัวตน |
| `POST /consent` | `{consent: true}` | `{consented: true}` — ครั้งแรกที่เปิด mini app |
| `POST /register` | มี HN: `{hn}` · ไม่มี HN: `{full_name, phone, national_id}` | `{registered: true, display_name}` (ต้องยินยอมก่อน ไม่งั้น `no_consent`) |
| `GET /my/packages` | – | `{packages: Package[], without_package, needs_blood, needs_fasting, notes: string[]}` ถ้ายังไม่มีแพ็กเกจ `packages` ว่าง `without_package: true` และ `needs_*`/`notes` เป็นค่าของการจองแบบไม่มีแพ็กเกจ (เจาะเลือด + งดอาหาร) |
| `GET /booking/days` | – | ดูด้านล่าง |
| `POST /booking/hold` | `{date, session}` | `{date, session, expires_at, now}` |
| `POST /booking/confirm` | – | `Booking` (สถานะ `pending_staff`) กดซ้ำหลังจองสำเร็จแล้ว ได้นัดเดิมกลับมา (ไม่สร้างใหม่) |
| `GET /my/booking` | – | `{booking: Booking\|null, last_canceled: {date, session}\|null, cancel_reasons: [{code, label}]}` |
| `GET /my/booking/slip` | – | ไฟล์รูป (`image/jpeg` หรือ `image/png`) ต้องส่ง header ตัวตน จึงใช้ `<img src>` ตรงๆ ไม่ได้ ให้ fetch เป็น blob |
| `POST /my/booking/cancel` | `{reason: <code>\|null, wants_reschedule: bool}` | `{canceled: true}` นัด `pending_staff` คืนที่นั่งทันที นัด `confirmed` กันที่นั่งไว้จนเจ้าหน้าที่ยกเลิกใน MEDHIS |

`GET /booking/days`
```jsonc
{ "needs_blood": true, "needs_fasting": true, "without_package": false,   // true = จองโดยไม่มีแพ็กเกจ
  "days": [ { "date": "2026-12-14", "am_available": true, "pm_available": false, "fasting_am_only": true } ],  // 5 วัน
  "sessions": { "AM": "08:30", "PM": "13:00" },
  "hold_ttl_minutes": 15,
  "hold": { "date": "2026-12-14", "session": "AM", "expires_at": "2026-12-10T09:24:00" },   // หรือ null
  "now": "2026-12-10T09:09:00" }       // เวลาเซิร์ฟเวอร์ ใช้คำนวณเวลานับถอยหลัง = expires_at − now
```
- **จองโดยไม่มีแพ็กเกจ (2026-12-19):** ผู้ป่วยที่ยังไม่ได้ทำแบบคัดกรอง หรือไม่ได้เลือกแพ็กเกจ จองได้ เจ้าหน้าที่เลือกแพ็กเกจให้ในวันตรวจ ระบบถือว่า**ต้องเจาะเลือดและงดอาหาร** (แพ็กเกจเกือบทุกตัวเป็นแบบนี้) จึงเลือกได้เฉพาะช่วงเช้าและเห็นข้อความเตรียมตัวเรื่องงดอาหารและเจาะเลือด นัดแบบนี้มี `packages: []`, `items: []`, `without_package: true` ค่าที่ถือว่าเป็นอยู่ที่ `service.py: NO_PACKAGE_NEEDS_BLOOD`, `NO_PACKAGE_NEEDS_FASTING` รหัส error `no_package` เลิกใช้แล้ว
- `pm_available: false` + `fasting_am_only: true` = ปิดเพราะต้องงดอาหาร (ไม่ใช่เต็ม) ให้แสดงข้อความต่างจาก "เต็ม"
- **กดยืนยันซ้ำ (2026-12-19):** คำขอแรกที่มาถึงเป็นเจ้าของที่นั่งที่กันไว้คนเดียว คำขอที่มาระหว่างนั้นได้ `confirm_in_progress` (409) คำขอที่มาหลังจองเสร็จได้ `Booking` เดิม (200) ที่นั่งของนัดไม่หายในทุกกรณี
- เลือกวัน/ช่วงใหม่ = เรียก `hold` ซ้ำ ที่กันไว้เดิมถูกแทน · หลัง `expires_at` ยังเรียก `confirm` ได้ จะสำเร็จถ้าช่วงนั้นยังมีที่

### หน้าจำลองเว็บคัดกรอง (ชั่วคราว จะถูกลบเมื่อเว็บของทีมเพื่อนพร้อม)
| Method + path | Body | ตอบ |
|---|---|---|
| `GET /screening/catalog` | – | `Package[]` |
| `POST /screening/mock` | `{token, package_codes: string[]}` | `{saved: <จำนวน>}` |

## เจ้าหน้าที่ (ต้องมี cookie ยกเว้น login)
| Method + path | Body | ตอบ |
|---|---|---|
| `POST /admin/login` | `{username, password}` | `{username, role}` + ตั้ง cookie |
| `POST /admin/logout` | – | `{ok: true}` |
| `GET /admin/me` | – | `{username, role}` หรือ 401 |
| `GET /admin/bookings?status=` | `status` = `pending_staff` \| `confirmed` \| `canceled` \| `medhis_cancel` \| ไม่ส่ง = ทั้งหมด | `AdminBooking[]` เรียงตามวันนัด |
| `GET /admin/bookings/{id}` | – | `AdminBooking` (เลขบัตรเต็ม) |
| `POST /admin/bookings/{id}/confirm` | `multipart/form-data`: `slip` (ไฟล์ JPEG/PNG ≤ 5 MB), `hn` (ข้อความ ไม่บังคับ) | `AdminBooking` สถานะ `confirmed` |
| `GET /admin/bookings/{id}/slip` | – | ไฟล์รูป |
| `POST /admin/bookings/{id}/medhis-canceled` | – | `{ok: true}` ที่นั่งของนัดนี้ว่างให้คนอื่นจองนับจากตอนนี้ (2026-12-12) |
| `GET /admin/config` | – | `Config` |
| `PUT /admin/config` | บางส่วนของ `Config` (ไม่รวม `overrides`) ถ้าส่ง `holidays` ต้องส่ง**ทั้งรายการ** (แทนของเดิม) วันที่รูปแบบ `YYYY-MM-DD` ไม่เกิน 400 วัน; `holiday_names` ส่งเฉพาะชื่อที่เพิ่มหรือแก้ ชื่อของวันที่ถูกลบจะหายไปเอง วันที่ถูกลบระบบจะไม่เติมกลับมาเอง (ใส่กลับเองได้) `holiday_sources` และ `holiday_auto` ส่งมาก็ไม่มีผล | `Config` |
| `PUT /admin/overrides` | `{date, closed, am_capacity, pm_capacity, pm_blood_max}` (ค่าว่าง/null = ใช้ค่าปกติ) | `Config` |
| `DELETE /admin/overrides/{date}` | – | `Config` |
| `GET /admin/occupancy` | – | 10 วันทำการ: `[{date, AM: {capacity, blood_max, booked, held, waiting_medhis_cancel, blood}, PM: {…}}]` (`waiting_medhis_cancel` = ที่นั่งของนัดที่ยกเลิกแล้วแต่ยังไม่ได้ยกเลิกใน MEDHIS ยังจองไม่ได้) |

```jsonc
// Config
{ "sessions": [ { "name": "AM", "start": "08:30", "capacity": 10, "blood_max": null },
                { "name": "PM", "start": "13:00", "capacity": 10, "blood_max": 5 } ],
  "days_shown": 5, "day_cutoff": "16:00", "min_lead_working_days": 2, "hold_ttl_minutes": 15,
  "holidays": ["2026-12-16", "2026-12-31"],            // วันที่ปิดรับจอง (เสาร์-อาทิตย์ปิดอยู่แล้ว)
  "holiday_names": { "2026-12-31": "วันสิ้นปี" },       // ชื่อไว้แสดงผลเท่านั้น วันที่ไม่มีชื่อก็ได้
  "holiday_sources": { "2026-12-31": "system" },       // อ่านอย่างเดียว: "system" = ระบบเติม, "staff" = เจ้าหน้าที่เพิ่ม
  "holiday_auto": { "enabled": true, "library_version": "0.110", "years": [2026, 2027] },   // อ่านอย่างเดียว: ปีที่ระบบเติมให้เอง
  "notes": { "fasting": "…", "blood": "…", "pm_blood": "…" },
  "overrides": [ { "date": "2026-12-25", "closed": true, "am_capacity": null, "pm_capacity": null, "pm_blood_max": null } ] }
```
