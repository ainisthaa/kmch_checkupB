# kmch_chatbot — MongoDB Schema (เอกสารอ้างอิงจริง แทน schema.dbml เดิม)

**MongoDB ไม่มี FK บังคับจริง** — ฟิลด์ที่เขียนว่า "ref" เป็นแค่การอ้าง `_id` ของ collection อื่นโดยไม่มี DB คอยตรวจความถูกต้องให้ ต้อง validate เองในโค้ดแอปทุกจุดที่เขียน/อ่านความสัมพันธ์นี้

สรุปการเปลี่ยนแปลงจาก `schema.dbml` (MySQL เดิม):
- ย้ายทั้งระบบจาก MySQL → MongoDB (เหตุผล: อาจารย์กำหนด)
- `appointment_slots` → `clinic_schedule_monthly` (v3) → เพิ่ม `capacity` กลับมา (v4, ดู `book_reschedule_request.md`)
- `rag_documents` (3 pool) → `knowledge_base` (5 pool: faq, service, pharmacy, appointment, rights)
- `service_prices` **ยังคงอยู่เป็น collection แยก** (โครงสร้าง ไม่ใช่ unstructured) — `ask_price` ต้องการตัวเลขแม่นยำ ค้นด้วย text match ตรงๆ ไม่ผ่าน semantic search ของ `knowledge_base` (แก้ไขจากที่เคยตีความผิดไว้ก่อนหน้า) — **แก้ 2026-11-07:** ยังไม่ผ่าน `knowledge_base` แต่หาแถวด้วยชื่อ/`aliases` ตรงเป๊ะ แล้วตามด้วย bge-m3 บน `name_embedding` ตัวเลขยังอ่านจาก `price` ตรงๆ (ดู `specs/price_lookup.md`)
- เพิ่ม `import_row_errors` — เก็บ log รายแถวที่ import ล้มเหลว (ก่อนหน้านี้ `import_batches` เก็บแค่ตัวเลขสรุป ไม่มีรายละเอียดราย row)
- เพิ่ม `appointment_requests` (ใหม่ทั้งหมด — จองใหม่/เลื่อนผ่าน LINE รอเจ้าหน้าที่คอนเฟิร์ม)
- `appointments` เพิ่ม `reminder_status`, `reminder_sent_at`
- `chat_log.intent` (เดี่ยว) → `chat_log.intents` (array — multi-label)
- **จองตรวจสุขภาพ v2 (ข้อเสนอ ดู `specs/checkup_data_model.md`, `specs/checkup_booking_v2.md`):**
  เพิ่ม `checkup_items`, `booking_configs`, `booking_day_overrides`, `seat_claims`;
  `health_packages` เพิ่ม `item_codes`/`needs_blood`/`requires_fasting`;
  `appointment_requests` เพิ่ม `session`/`item_codes`/`needs_blood`/`needs_fasting`, status `"canceled"` และฟิลด์ข้อมูลการยกเลิก
  (ยังไม่มีโค้ดอ่าน/เขียนฟิลด์เหล่านี้ — ใช้ตอนทำชั้น DB)
- **Flow ตรวจสุขภาพ 2026-12-05 (ดู `specs/checkup_end_to_end_flow.md`; โค้ดอยู่ใน `app/checkup/`):**
  `patients` เพิ่ม `phone`/`national_id_enc` และ `hn` กลับเป็น nullable (ชื่อ เบอร์โทร เลขบัตร ใช้แทนการผูก HN สำหรับตรวจสุขภาพ);
  เพิ่ม `screening_sessions`; `package_screenings` เปลี่ยนเป็นเว็บเพื่อนเขียนเองในฐานข้อมูลร่วม;
  `appointment_requests` สถานะ `pending_staff`/`confirmed`/`canceled` + ใบนัด (`slip_image`, `slip_sent_at`) + `medhis_cancel_needed`/`medhis_canceled_at`;
  `booking_configs` ใช้ `min_lead_working_days` แทน `booking_cutoff_minutes`/`cancel_before_hours`
- **ลำดับใหม่ 2026-12-10 (แทนข้อ "ชื่อ เบอร์โทร เลขบัตร ใช้แทนการผูก HN" ด้านบน):** คัดกรองก่อนโดยไม่ขอ consent/ตัวตน;
  consent ขอครั้งแรกที่เปิด mini app; ให้ `hn` ก่อน ไม่มีจึงเป็นชื่อ เบอร์โทร เลขบัตร → `patients.identity_method`;
  `screening_sessions.patient_id` เป็น nullable (จับคู่ด้วย `line_user_id`)

---

## `services`
```
{
  _id,
  name_th,             // string, required
  name_en,             // string, nullable
  kind,                // "clinic" | "ancillary"
  is_active,           // boolean, default true
  booking_window_days, // int, nullable — นัดล่วงหน้าได้กี่วันสำหรับบริการนี้
                        // (ใหม่ — ดู book_reschedule_request.md) null = ใช้ค่า
                        // default ของระบบ (14 วัน) แต่ละคลินิก/บริการตั้งค่า
                        // ต่างกันได้ เพราะคิวยาว-สั้นไม่เท่ากันจริง เช่นคลินิก
                        // เฉพาะทางบางที่คิวยาวเป็นเดือน ควรเปิดให้นัดได้ไกลกว่า
                        // 14 วัน ส่วนคลินิกทั่วไปที่หมุนเวียนเร็วอาจแค่ 7 วันพอ
  department_aliases   // array[string], default [] — **ใหม่ (แก้ bug: เดิมไม่มี
                        // ทางผูก appointments เข้า service_id ได้เลย)** ชื่อแผนก
                        // ดิบจาก MEDHIS ("Department Name" ดู import_medhis.md)
                        // ที่ตรงกับบริการนี้ — ต้องผูกด้วยมือ เพราะชื่อแผนกจาก
                        // MEDHIS กับ name_th (มาจากไฟล์ตารางออกตรวจคนละไฟล์)
                        // ไม่การันตีตรงกันเป๊ะ (เช่น name_th="คลินิกกระดูกและข้อ"
                        // แต่ MEDHIS เขียน "คลินิกกระดูก-ข้อ" ก็เป็นไปได้)
                        // ว่าง [] = ยังไม่ผูก → appointments ของแผนกนี้จะมี
                        // service_id=null ไปก่อน (ดูผลกระทบใน book_reschedule_request.md)
}
```

## `patients`
```
{
  _id,
  line_user_id,  // string, **nullable (2026-12-01)** unique เฉพาะแถวที่มีค่า — null = สร้างจากการจองแทนลูก
                 // (specs/child_booking.md) มีค่า = 1 LINE ผูกกับ HN เดียวถาวร (v6 — ตัดระบบ
                 // "1 LINE หลายคน" ออกทั้งหมด ดู claim_appointment.md v6 สำหรับเหตุผล/ประวัติ)
  full_name,     // string, nullable — เก็บไว้แสดงผลเท่านั้น ไม่ใช้ยืนยันตัวตนแล้ว (v3) — null เมื่อสร้างจาก
                 // ฟอร์ม book_appointment ที่ HN ไม่ตรงกับนัดเดิมเลย (คนไข้ใหม่ ไม่เคยมีนัดในระบบมาก่อน
                 // ดู book_reschedule_request.md) เจ้าหน้าที่เติมย้อนหลังตอนคีย์นัดเข้า MEDHIS
  identity_method, // "hn" | "id_card", nullable — (2026-12-10) ผู้ป่วยตรวจสุขภาพให้ข้อมูลแบบไหนใน mini app: มี HN ให้แค่ hn;
                 // ไม่มี HN ให้ full_name + phone + national_id_enc (hn ที่ผู้ป่วยกรอกเองยังไม่ได้ตรวจกับ MEDHIS)
  phone,         // string, nullable — **กลับมา 2026-12-05 เฉพาะ flow ตรวจสุขภาพ** (ใช้ติดต่อ/ให้เจ้าหน้าที่ทำนัด
                 // ไม่ใช้ยืนยันตัวตนแบบ v4) ดู checkup_end_to_end_flow.md
  national_id_enc, // string, nullable — **ใหม่ 2026-12-05** เลขบัตรประชาชน **เข้ารหัสก่อนเก็บ** ห้ามเก็บ/แสดงเป็นข้อความธรรมดา
                 // ห้ามลง chat_log ใช้ให้เจ้าหน้าที่หา/สร้าง HN ใน MEDHIS ตอนทำนัดตรวจสุขภาพ ต้องอยู่ในข้อความ consent
  hn,            // string, **nullable อีกครั้ง (2026-12-05)** — คนไข้ที่เข้าทาง flow ตรวจสุขภาพยังไม่มี HN
                 // เจ้าหน้าที่เติมตอนทำนัดลง MEDHIS; flow อื่นยังเป็นไปตาม v6 ด้านล่าง (เดิม: required (v6 — เดิม nullable เพราะเคย claim ผ่านเบอร์โทรได้ด้วย ตอนนี้ตัดเบอร์
                 // โทรออกจากการยืนยันตัวตนแล้ว เหลือ HN เป็นช่องทางเดียว จึงต้องมีค่าเสมอ)
  language,      // "th" | "en", default "th"
  created_at,
  last_verified_at  // datetime, nullable — เซ็ตครั้งเดียวตอนผูกตัวตนสำเร็จผ่านการจับคู่ HN กับนัดจริง
                     // (ไม่มี expiry/sliding window อีกต่อไป — v6 ตัดออก ผูกแล้วถาวร) null = สร้างจาก
                     // ฟอร์ม book_appointment ที่ยังไม่เคยจับคู่กับนัดจริงเลย (ดู admin_panel.md badge)
}
// index: line_user_id (unique, partial เฉพาะที่มีค่า), hn
```
**v6 (2026-10-31): ลบ `phone` field ออกทั้งหมด** — เคยใช้เป็นช่องทางยืนยันตัวตนสำรองคู่กับ HN (v4)
แต่ตัดสินใจเลิกใช้เบอร์โทรยืนยันตัวตนแล้ว (เหตุผล/ประวัติเต็มดู `claim_appointment.md` v6) ตรวจสอบแล้วว่า
ไม่มีสเปกอื่นอ้างอิง field นี้เพื่อจุดประสงค์อื่นนอกจากยืนยันตัวตน จึงลบทิ้งแทนที่จะปล่อยเป็น field ที่ไม่ใช้งาน

## `clinic_schedule_monthly`
```
{
  _id,
  service_id,         // ref services._id, required
  doctor_name,        // string, nullable — ไม่มี collection doctors แยก
  effective_month,    // date, required — วันแรกของเดือน
  day_of_week,        // int 0-6, nullable — ใช้คู่กับ week_of_month
  week_of_month,       // string เช่น "2,4", nullable = ทุกสัปดาห์
  specific_date,        // date, nullable — แทน day_of_week สำหรับวันเฉพาะ
  time_start,            // time, required
  time_end,              // time, required
  walkin_capacity,       // int, nullable — โควตาเฉพาะคนไม่มีนัด
  raw_note,              // string, nullable — แอดมินแก้ตรงแถวเมื่อหมอเลื่อน/ยกเลิก ไม่เก็บประวัติ
  capacity               // int — จำนวนรับได้ทั้งวันของ entry นี้ (ทุกประเภทรวมกัน)
}
// index: (service_id, effective_month)
```

## `import_batches`
```
{
  _id,
  admin_id,      // ref admins._id, required
  file_name,     // string, required
  rows_total,    // int, required
  rows_new,      // int — insert ใหม่ (v4: แยกจาก rows_updated เพราะเป็น upsert)
  rows_updated,  // int — อัปเดตแถวเดิม
  rows_failed,   // int, default 0
  imported_at
}
```

## `import_row_errors` (ใหม่)
```
{
  _id,
  import_batch_id,  // ref import_batches._id, required
  row_number,        // int — ลำดับแถวในไฟล์ต้นฉบับ (นับจาก header) ใช้ย้อนหาแถวจริงในไฟล์
  raw_row,           // object — ข้อมูลดิบทั้งแถวตามที่อ่านได้จากไฟล์ (เก็บไว้ debug)
  reason             // string — เหตุผลที่ล้มเหลว เช่น "เบอร์โทรว่าง", "วันเวลานัดแปลงรูปแบบไม่ได้"
}
```
// index: import_batch_id — ใช้ query "แถวที่ล้มเหลวของการนำเข้าครั้งนี้" ในหน้าแอดมิน

## `service_prices`
```
{
  _id,
  service_id,      // ref services._id, nullable — บางรายการ (เช่นวัคซีน) ยังไม่ยืนยันแผนกที่ให้บริการ
  item_name_th,    // string, required
  item_name_en,    // string, nullable
  category,        // "imaging" | "lab" | "vaccine" | "room" — แก้จากที่เคยเขียนผิด (pharmacy/consultation/other ไม่มีจริงในข้อมูล kmch_clean.xlsx) ดู specs/import_catalog_data.md
  price,           // decimal, required
  unit,            // string, nullable
  note,            // string, nullable
  is_active,       // boolean, default true
  aliases,         // array[string], default [] — ชื่อที่ผู้ป่วยใช้เรียกจริง แอดมินเติมจากคิว answered=false (ใหม่ — specs/price_lookup.md)
  name_embedding   // array[float] 1024 มิติ, nullable — bge-m3 ของชื่อรายการ + aliases, generate ใหม่ทุกครั้งที่แก้ชื่อ/aliases
}
```
// ask_price: หาแถวด้วยชื่อ/aliases ตรงเป๊ะก่อน ไม่เจอค่อยเทียบ name_embedding — ตัวเลขอ่านจาก price ตรงๆ ไม่ผ่าน LLM (specs/price_lookup.md)
// (เดิม: text match กับ item_name_th/item_name_en ตรงๆ อย่างเดียว — เลิกใช้เพราะข้อความจริงพิมพ์ผิด/ใช้ชื่อชาวบ้านจนหาไม่เจอ)

## `health_packages` (ใหม่ — ดู `specs/health_package_screening.md`)
```
{
  _id,
  package_name_th,        // string, required
  package_name_en,        // string, nullable
  price,                  // decimal, required
  description_th,         // string, nullable
  service_id,             // ref services._id, nullable — ผูกกับคลินิก/บริการที่ใช้จองคิวตรวจจริง
                           // เพิ่ม service "คลินิกตรวจสุขภาพ" เข้า catalog แล้ว (2026-11-01 ดู
                           // specs/import_catalog_data.md) ผูกได้จริงแล้ว
  external_package_code,  // string, nullable, unique — ชื่อ/code ที่เว็บคัดกรองของทีมเพื่อนใช้
                           // อ้างอิงแพคเกจนี้ (ใช้ match ตอน webhook ส่งผลกลับมา)
  item_codes,              // array[string], default [] — ใหม่ (จองตรวจสุขภาพ v2) รหัสรายการตรวจในแพ็กเกจ
                           // อ้าง checkup_items.code (ฝัง array แทนตารางกลาง — แพ็กเกจมีน้อย อ่านบ่อย)
  needs_blood,             // boolean, nullable — ใหม่ = OR ของ checkup_items.needs_blood ในแพ็กเกจ (denormalize
  requires_fasting,        // boolean, nullable — ใหม่ = OR ของ requires_fasting) คำนวณใหม่ทุกครั้งที่แก้ item_codes
                           // หรือแก้ checkup_items; null = ยังไม่ได้ผูกรายการ
  is_active,               // boolean, default true
  aliases,                 // array[string], default [] — เหมือน service_prices (ask_price ค้นทั้ง 2 collection — specs/price_lookup.md)
  name_embedding           // array[float] 1024 มิติ, nullable — เหมือน service_prices
}
```

## `screening_sessions` (ใหม่ 2026-12-05 — ดู `specs/checkup_end_to_end_flow.md`)
```
{
  _id,
  token,          // string, required, unique — รหัสสุ่มที่แนบไปกับลิงก์เว็บคัดกรอง (เว็บเพื่อนเห็นแค่ค่านี้)
  line_user_id,   // string, required
  patient_id,     // ref patients._id, **nullable (2026-12-10)** — คัดกรองทำก่อนลงทะเบียน จึงยังไม่มีผู้ป่วย เติมย้อนหลังตอน register
                  // (จับคู่ผลคัดกรองกับคนด้วย line_user_id)
  created_at      // datetime — เก็บถาวร (เดิมอยู่ Redis TTL 24 ชม. ใช้ไม่ได้แล้วเพราะไม่มี webhook)
}
// index: token (unique), line_user_id
// เราเป็นผู้เขียน collection นี้เท่านั้น เว็บเพื่อนไม่ควรมีสิทธิ์อ่าน
```

## `package_screenings` (2026-12-05 — **เว็บเพื่อนเขียนเอง** ในฐานข้อมูลร่วม; เดิมดู `specs/health_package_screening.md`)
```
{
  _id,
  session_token,                   // string, required — เว็บเพื่อนเขียน = screening_sessions.token
  external_package_code,           // string, required — เว็บเพื่อนเขียน = health_packages.external_package_code
                                    // (1 แถวต่อ 1 แพ็กเกจที่คนไข้เลือก)
  screened_at,                     // datetime — เว็บเพื่อนเขียน
  // --- ด้านล่างเราเติมเองตอนคนไข้เปิดริชเมนู "โปรแกรมตรวจสุขภาพ" (จับคู่ token → คนไข้ → แพ็กเกจ) ---
  line_user_id,                    // string, nullable
  patient_id,                      // ref patients._id, nullable
  health_package_id,               // ref health_packages._id, nullable — null ถ้ารหัสไม่ตรง catalog
  booked_appointment_request_id    // ref appointment_requests._id, nullable — เติมถ้าจองจริง (วัด conversion ของ G5)
}
// index: session_token, line_user_id
// สิทธิ์: บัญชีฐานข้อมูลของเว็บเพื่อนควรเขียนได้เฉพาะ collection นี้ (ไม่เห็น patients ที่มีเลขบัตรประชาชน)
// ไม่มี webhook / push แล้ว; ฟิลด์เดิม external_package_raw ถูกแทนด้วย external_package_code
```

## `appointments`
```
{
  _id,
  patient_id,          // ref patients._id, nullable จนกว่าจะผูกตัวตน (ด้วย HN เท่านั้น — v6)
                        // — ตั้งค่าได้ 2 จุด: (1) import_medhis.md ตอน upsert ถ้า hn_raw ตรงกับ
                        // patients.hn ที่ผูกไว้แล้ว ตั้งทันที (2) claim_appointment.md ตอนผูกตัวตน
                        // ใหม่สำเร็จ อัปเดตย้อนหลังทุกแถวที่ hn_raw ตรง
  import_batch_id,     // ref import_batches._id, nullable
  source,              // "medhis_import" (ค่าเดียวตอนนี้ — เพิ่ม "chatbot" ทีหลังถ้าเปิดจองตรงในอนาคต)
  external_ref,         // string, unique — เลขนัด MEDHIS, key สำหรับ upsert
  phone_raw,             // string, nullable — raw ข้อมูลเบอร์จาก MEDHIS import เก็บไว้แสดงผล/อ้างอิง
                          // เท่านั้น **ไม่ใช้จับคู่ตัวตนแล้ว (v6 — ใช้ HN อย่างเดียว)**
  patient_name_raw,      // string
  hn_raw,                // string, nullable
  doctor_name,           // string, nullable
  department_raw,        // string, required — **ใหม่ (แก้ bug)** ชื่อแผนกดิบจาก
                          // MEDHIS "Department Name" (เดิมใช้สร้าง external_ref
                          // อย่างเดียว ไม่เคยเก็บเป็น field แยก ทำให้ query
                          // แยกตามบริการไม่ได้เลย — ดู book_reschedule_request.md)
  service_id,             // ref services._id, nullable — **ใหม่ (แก้ bug)**
                          // lookup จาก services ที่ department_aliases มี
                          // department_raw นี้อยู่ — null ถ้ายังไม่มี service
                          // ไหนผูก alias นี้ไว้ (ดูผลกระทบใน book_reschedule_request.md)
  appt_datetime,         // datetime, required
  status,                // "booked" | "cancelled" | "completed" | "no_show"
  confirm_status,        // "pending" | "confirmed" | "cancel_requested"
  confirmed_at,          // datetime, nullable
  reminder_status,       // "not_sent" | "sent" | "reconfirmed" | "cannot_attend" | "no_response", default "not_sent"
  reminder_sent_at,      // datetime, nullable
  superseded_by_request_id, // ref appointment_requests._id, nullable (2026-12-01) — ผู้ป่วยเลื่อนนัดนี้ผ่าน LINE แล้ว
                          // import ห้ามแตะ; reminder/รายการนัด/booked_count ถือว่านัดนี้ยกเลิก
                          // (book_reschedule_request.md v6)
  created_at
}
// index: external_ref (unique), hn_raw, appt_datetime (v6 — hn_raw แทน phone_raw เพราะเป็นช่องทาง
// จับคู่ตัวตนเดียวที่เหลืออยู่ ทั้งตอน import auto-match และตอนผูกตัวตนผ่าน claim_appointment.md)
// retention: *** ไม่มี TTL — เก็บถาวร (ตัดสินใจชัดเจนแล้ว ไม่ใช่แค่ไม่ได้เพิ่ม) ***
// ต่างจาก chat_log (7 วัน) เพราะ: (1) ขนาดเล็กมากแม้ไม่ลบเลย (≈34MB ที่ 3 ปี
// ดู specs/infrastructure_pdpa.md) (2) เป็นข้อมูลนัดหมาย/เวชระเบียนที่เกี่ยวข้อง
// ซึ่งกฎกระทรวงสาธารณสุขเรื่องเวชระเบียนบังคับเก็บนานกว่า 3 เดือนมาก (ต้องยืนยัน
// เลขที่แน่นอนกับ รพ. อีกที — ยังไม่ confirm) ไม่ใช่แค่ chat_log ที่ รพ.
// ยืนยันเพดาน 3 เดือนไว้ชัดแล้ว (3) รพ./MEDHIS ยังใช้ประวัตินัดต่อเนื่องเพื่อ
// ติดตามการรักษา ต่างจากข้อความแชทที่หมดประโยชน์หลังโต้ตอบจบ
```

## `appointment_requests`
```
{
  _id,
  patient_id,              // ref patients._id, required
  service_id,              // ref services._id, required
  request_type,            // "book" | "reschedule"
  related_appointment_id,  // ref appointments._id, nullable — บังคับมีถ้า request_type="reschedule"
  requested_datetime,      // datetime — วันเวลาที่เลือกผ่าน MiniApp
  status,                  // **ตรวจสุขภาพ (2026-12-05):** "pending_staff" (รอเจ้าหน้าที่ทำนัดลง MEDHIS) → "confirmed"
                            // (ส่งใบนัดแล้ว) → "canceled" (คนไข้ยกเลิกเองได้ทุกเมื่อก่อนเวลาเริ่มช่วงนัด)
                            // pending_staff และ confirmed นับที่นั่ง — **บริการอื่น:** "confirmed" เสมอตั้งแต่สร้าง (book_reschedule_request.md v4 —
                            // แก้เลขเวอร์ชันจาก "v3" ที่เขียนผิดไว้ก่อนหน้า (เจอจาก audit flow
                            // ทั้งระบบ) — v4 คือเวอร์ชันที่ตัดกลไกรอเจ้าหน้าที่ออกจริงตามประวัติ
                            // การเปลี่ยนแปลงในไฟล์นั้น auto-confirm ไม่รอเจ้าหน้าที่แล้ว) ค่า
                            // "pending_staff" | "rejected_retry" | "escalated" เป็นของ v1-v2
                            // (negotiation ผ่าน Flex Message) **เลิกใช้แล้ว** เก็บไว้ในเอกสาร
                            // เป็นประวัติเฉยๆ ไม่ลบออกจาก enum กัน record เก่าที่เคยมีค่านี้พังตอนอ่าน
  medhis_keyed_at,          // ใหม่ (book_reschedule_request.md v4) — datetime, nullable —
                            // เจ้าหน้าที่กดเองว่าคีย์นัดนี้เข้า MEDHIS จริงแล้วเมื่อไหร่ — null
                            // = ยังไม่ได้คีย์ (to-do ค้างอยู่) ใช้แทนกลไก confirm/reject แบบเดิมทั้งหมด
  matched_appointment_id,   // ref appointments._id, nullable (2026-12-01) — นัดจาก MEDHIS ที่ตรงกับคำขอนี้
                            // ตั้งตอน import (import_medhis.md) null = ยังไม่มาทาง import → นับที่นั่งและ
                            // แสดงในรายการนัดจากคำขอนี้ หลังมีค่าให้ใช้แถว appointments แทน
  round,                   // int — ของ v1-v2 เดิม **ไม่ใช้แล้วในระบบ auto-confirm** เก็บ field
                            // ไว้เฉยๆกัน schema เปลี่ยนกะทันหัน ไม่บังคับมีค่าอีกต่อไป
  assigned_admin_id,       // ref admins._id, nullable
  last_rejection_note,     // ของ v1-v2 เดิม **ไม่ใช้แล้ว** เก็บไว้เฉยๆเหมือน round
  // --- จองตรวจสุขภาพ v2 (ใหม่ — ดู specs/checkup_booking_v2.md; null สำหรับบริการอื่น) ---
  session,                 // "AM" | "PM", nullable — คนไข้เลือกเอง; needs_fasting=true ต้องเป็น "AM" เท่านั้น (2026-12-09) (requested_datetime = วัน + เวลาเริ่มช่วง 08:30/13:00)
  item_codes,              // array[string], nullable — รายการตรวจที่เลือกจริง (snapshot ตอนจอง)
  needs_blood,             // boolean, nullable — คำนวณจาก item_codes ตอนจอง (ไม่เปลี่ยนตามตาราง checkup_items ทีหลัง)
  needs_fasting,           // boolean, nullable
  canceled_at,             // datetime, nullable — ยกเลิกเอง ไม่ผ่านเจ้าหน้าที่ (status="canceled")
  cancel_reason,           // string, nullable — รหัสเหตุผล เช่น "schedule_conflict" "sick" (ข้ามได้ = null)
  cancel_hours_before,     // number, nullable — ยกเลิกก่อนเริ่มช่วงนัดกี่ชั่วโมง
  wants_reschedule,        // boolean, nullable — ผู้ป่วยบอกว่าจะขอเลื่อนต่อ
  active,                  // boolean — (2026-12-10) true ขณะ pending_staff/confirmed, ลบ field เมื่อยกเลิก
                           // unique partial index (patient_id, service_id) where active=true = 1 นัดต่อคนต่อบริการ
  package_codes,           // array[string] — external_package_code ที่จอง
  slip_content_type,       // string — "image/jpeg" | "image/png"
  slip_image,              // string, nullable — (2026-12-05) ที่อยู่ไฟล์ใบนัด JPEG ที่เจ้าหน้าที่อัปโหลดในหน้าแอดมิน
                           // (ที่เก็บไฟล์ต้องควบคุมสิทธิ์ — รูปมีข้อมูลคนไข้)
  slip_sent_at,            // datetime, nullable — ส่งใบนัดเข้า LINE คนไข้แล้ว (= เวลาที่ status เป็น "confirmed")
  medhis_cancel_needed,    // boolean, default false — ยกเลิกหลัง confirmed → งานค้างให้เจ้าหน้าที่ยกเลิกใน MEDHIS
  medhis_canceled_at,      // datetime, nullable — เจ้าหน้าที่กดว่ายกเลิกใน MEDHIS แล้ว
  // --- จองแทนลูก (2026-12-01 — specs/child_booking.md; ยังไม่มีโค้ดใช้) ---
  for_child,               // boolean, default false — true = patient_id เป็นของลูก
  booked_by_line_user_id,  // string, nullable — LINE ผู้ปกครองที่จอง ใช้ตรวจสิทธิ์ดู/เลื่อน/ยกเลิก
  guardian_confirmed_at,   // datetime, nullable
  guardian_consent_version, // string, nullable
  selection_channel,       // "miniapp_via_chat" | "miniapp_direct" (v5 — เดิมมีค่าเดียว "miniapp"
                            // ตอนยังไม่มีช่องทาง Rich Menu ตรง) "miniapp_via_chat" = เลือกคลินิก
                            // ในแชทก่อน MiniApp แค่วันเวลา (Flowchart หลัก), "miniapp_direct" =
                            // กด Rich Menu เลือกคลินิก+วันเวลาใน MiniApp เลย ดู book_reschedule_request.md v5
  created_at,
  updated_at
}
```

## `checkup_items` (ใหม่ — จองตรวจสุขภาพ v2, ดู `specs/checkup_data_model.md`)
```
{
  _id,
  code,                  // string, required, unique — เช่น "FBS", "EKG" อ้างจาก health_packages.item_codes / appointment_requests.item_codes
  name_th,               // string, required
  name_en,               // string, nullable
  needs_blood,           // boolean, required
  requires_fasting,      // boolean, required
  fasting_hours,         // int, nullable — ชั่วโมงที่ต้องงด (ไว้สร้างข้อความเตือน) null ถ้าไม่งด
  service_price_id,      // ref service_prices._id, nullable — ราคาแยกรายการอยู่ที่ service_prices ที่เดียว (ไม่ซ้ำ 2 ที่)
  is_active,             // boolean, default true
  confirmed_by_nurse_at  // datetime, nullable — null = ร่าง รอพยาบาลคลินิกตรวจสุขภาพยืนยัน
}
// index: code (unique)
```

## `booking_configs` (ใหม่ — ตั้งค่าจองต่อบริการ หน้าแอดมินแก้)
```
{
  _id,
  service_id,                // ref services._id, required, unique
  sessions,                  // array of { name:"AM"|"PM", start:"08:30", capacity:10,
                             //            blood_max: int|null }  (ค่าเริ่มต้นตรวจสุขภาพ: เช้า 08:30/10, บ่าย 13:00/10 เจาะเลือด ≤5)
  days_shown,                // int, default 5
  day_cutoff,                // "HH:MM", default "16:00" — จองก่อนเวลานี้ของวันทำการ นับวันนั้นเป็นวันจอง
                             // ตั้งแต่เวลานี้หรือวันหยุด นับวันทำการถัดไป (2026-12-07)
  min_lead_working_days,     // int, default 2 — วันนัดเร็วสุด = วันจอง + กี่วันทำการ
                             // (จันทร์ 10:00 → พุธ, จันทร์ 23:00 → พฤหัส, ศุกร์ 17:00 → พุธ) ยกเลิกได้ทุกเมื่อก่อนเวลาเริ่มช่วงนัด
  holidays,                  // array of "YYYY-MM-DD" — วันหยุดนักขัตฤกษ์ที่ปิดรับจอง (2026-12-10: ระบบเติมวันหยุดราชการไทย
                             // ของปีนี้และปีหน้าให้เอง — app/checkup/holidays.py; เจ้าหน้าที่แก้ได้ในหน้าแอดมิน)
  holiday_names,             // object { "YYYY-MM-DD": ชื่อวันหยุด } — ไว้แสดงผลเท่านั้น
  holiday_sources,           // object { "YYYY-MM-DD": "system" | "staff" } — ใครใส่วันนั้น
  holidays_removed,          // array of "YYYY-MM-DD" — วันที่เจ้าหน้าที่ลบ ระบบจะไม่เติมกลับ
  holidays_synced_on,        // "YYYY-MM-DD" — วันที่เติมอัตโนมัติครั้งล่าสุด (เติมวันละครั้ง)
  hold_ttl_minutes           // int, default 15 — ล็อกที่นั่งคงที่ ไม่ต่ออายุ ไม่ปล่อยเมื่อปิด mini app (2026-12-07; เดิม 5)
                             // (ไม่มี allow_pm_when_fasting — กติกาตายตัว 2026-12-09: ต้องงดอาหารเลือกได้แค่เช้า ไม่ต้องงดเลือกเช้า/บ่ายเอง)
}
// index: service_id (unique)
```

## `booking_day_overrides` (ใหม่ — แก้ความจุ/ปิดเป็นรายวัน)
```
{
  _id,
  service_id,       // ref services._id, required
  date,             // date, required
  closed,           // boolean, default false
  am_capacity,      // int, nullable — null = ใช้ค่าจาก booking_configs
  pm_capacity,      // int, nullable
  pm_blood_max      // int, nullable
}
// index: (service_id, date) unique
```

## `seat_claims` (จองตรวจสุขภาพ — 1 เอกสาร = 1 ที่นั่ง หรือ 1 โควตาเจาะเลือด; ดู `specs/checkup_system.md`, โค้ด `app/checkup/service.py`)
```
{
  _id,
  service_id,     // ref services._id, required
  date,           // string "YYYY-MM-DD"
  session,        // "AM" | "PM"
  kind,           // "seat" | "blood"
  slot_key,       // "S01".."S10" (ที่นั่ง ตามความจุ) หรือ "B1".."B5" (โควตาเจาะเลือดของช่วงที่มี blood_max)
                  // นัดที่ต้องเจาะเลือดในช่วงที่มีโควตา ถือ 2 เอกสาร: ที่นั่ง 1 + โควตา 1 (claim_id เดียวกัน)
  claim_id,       // string — ผูกเอกสารของการจองครั้งเดียวกัน
  patient_id,     // ref patients._id, required
  needs_blood,    // boolean
  needs_fasting,  // boolean
  item_codes,     // array[string] — snapshot รายการตรวจ
  package_codes,  // array[string] — external_package_code ที่เลือก
  status,         // "held" | "confirming" (กำลังยืนยัน, ชั่วคราว) | "booked"
  expires_at,     // datetime (เวลาไทยแบบ naive) เฉพาะ held — กติกาใช้ค่านี้ตัดสินว่าล็อกหมดอายุหรือยัง
  expires_utc,    // datetime UTC เฉพาะ held — ให้ TTL index ลบเอกสารทิ้ง (โค้ดไม่พึ่งการลบนี้)
  request_id,     // ref appointment_requests._id — เติมเมื่อ booked
  waiting_medhis_cancel // boolean — นัด confirmed ที่ผู้ป่วยยกเลิกแล้ว แต่เจ้าหน้าที่ยังไม่ได้ยกเลิกใน MEDHIS:
                  //   ที่นั่งยังนับว่าถูกใช้ ลบเอกสารเมื่อกด "ยกเลิกใน MEDHIS แล้ว" (2026-12-12)
}
// index: (service_id, date, session, slot_key) unique — ชน = มีคนได้ช่องนั้นแล้ว ลองช่องถัดไป หมด = เต็ม
// index: expires_utc (TTL, expireAfterSeconds: 0)
```

## `line_outbox` (ชั่วคราว — ข้อความที่ควรส่ง LINE เมื่อยังไม่ได้เชื่อม LINE)
```
{ _id, line_user_id, kind, request_id, text, created_at }
```

## `chat_log`
```
{
  _id,
  line_user_id,           // string, required — เก็บไว้เสมอไม่ว่าจะผูกตัวตนแล้วหรือยัง
                           // (patient_id อาจเป็น null แต่ยัง push กลับไปหาคนนี้ได้ด้วย field นี้
                           //  จำเป็นสำหรับ admin_panel.md หัวข้อ 7 "ตอบย้อนหลังผ่านแอดมิน")
  patient_id,             // ref patients._id, nullable
  message,                // string, required
  language,               // "th" | "en"
  intents,                 // array of string — multi-label เช่น ["ask_price","ask_lab_test_info"]
  intent_confidences,       // object เช่น {"ask_price": 0.91, "ask_lab_test_info": 0.77}
  answered,                 // boolean
  answered_source,          // { pool: "service", doc_id: ObjectId } — nullable, polymorphic
                            // (manual answer จากแอดมิน: pool="manual_admin")
                            // ask_price ใช้ { collection: "service_prices" | "health_packages", doc_id } แทน pool
                            // (specs/price_lookup.md) — ราคาไม่ได้อยู่ใน knowledge_base จึงไม่มี pool
  reward,                   // float, nullable — จากสัญญาณผู้ใช้ อัปเดตย้อนหลัง
  created_at
}
// index: (answered, created_at)
// retention (แก้ใหม่ — เดิมลบที่ 3 เดือน): เก็บข้อความดิบแค่ 7 วันบน server มหาลัย แล้วลบ
// ก่อนลบ: mask (HN/ID/เบอร์/ชื่อ ตาม specs/pii_masking.md ขอบเขตที่ 2) แล้ว insert เข้า
// chat_log_archive (เก็บถาวรไม่มีกำหนด — server มหาลัย; เดิมวางไว้ที่ server นอก ยกเลิกแล้ว 2026-11-12) — ดู specs/infrastructure_pdpa.md
// (TTL index บน created_at 7 วัน + job archive-then-delete ยังไม่เลือกว่า implement ยังไง)
```

## `chat_log_archive` (มาสก์แล้ว เก็บถาวร ไม่ใช่ PII อีกต่อไป — อยู่บน server มหาลัย)
```
{
  _id,
  original_chat_log_id,  // ref chat_log._id เดิมบน server มหาลัย (เผื่อย้อนสืบ แม้ต้นฉบับถูกลบไปแล้วหลัง 7 วัน)
  message,                // string — ผ่าน mask แล้ว ([HN]/[ID]/[PHONE]/[NAME] ตาม specs/pii_masking.md ขอบเขตที่ 2)
  language,
  intents,
  intent_confidences,
  answered,
  answered_source,
  created_at,             // เวลาที่เกิดข้อความต้นฉบับ
  archived_at             // เวลาที่ mask + ย้ายเข้ามา
}
// *** ห้ามมี line_user_id / patient_id ในนี้เด็ดขาด *** — ใส่แล้วจะ re-identify คนไข้ได้ทันที
// ทำลายจุดประสงค์ของการ mask ทั้งหมด (ต่างจาก chat_log ที่ต้องมี 2 field นี้)
// ไม่มี retention — เก็บถาวร (มาสก์แล้ว ไม่เข้าข่าย PDPA มาตรา 26 อีกต่อไป)
// ใช้เป็นแหล่งข้อมูลให้ specs/seed_knowledge_base.md (โต knowledge_base.question_examples)
// และพัฒนา/ปรับปรุงโมเดลในอนาคต — ดู specs/pdpa_consent.md ข้อ 2
```

## `knowledge_base`
```
{
  _id,
  pool,               // "faq" | "service" | "pharmacy" | "appointment" | "rights"
  service_id,         // ref services._id, nullable — ผูกเนื้อหากับคลินิกเมื่อเจาะจง
  question_examples,  // array[string], required (อย่างน้อย 1) — คำถามจริงที่คนไข้ถาม
                       // (คำเดิมที่เจอในแชท) ใช้เป็นฐานสำหรับ generate embedding
                       // *** ไม่ใช่ content_th *** ดูเหตุผลใน specs/rag_retrieval.md
                       // (เพิ่มฟิลด์นี้ทีหลัง — ของเดิมที่ seed ไว้ 324 document ไม่มี
                       // ฟิลด์นี้ ต้อง re-seed ใหม่จากไฟล์ต้นฉบับ)
  source_type,        // ทางที่ document เข้ามา (2026-12-03 — เดิม "chat_log" | "official_document")
                       //   "pool_excel"  = นำเข้าจากไฟล์ Excel รายหมวด KB v2 (app/import_kb_pools.py) — ชุดที่ใช้งานจริง
                       //   "chat_log"    = KB v1 ที่ seed จาก seed/knowledge_base_seed.csv (ตรึงไว้สำหรับ rag_evaluation.md)
                       //                   ปิดด้วย import_kb_pools --retire-v1 เมื่อเปิด KB v2
                       //   "admin_reply" = เจ้าหน้าที่ตอบจากหน้า "คำถามที่บอทตอบไม่ได้" (admin_panel.md หัวข้อ 7)
                       //   "official_document" ยังไม่มี เอกสารของ รพ. เข้าทางไฟล์ Excel (origin = "hospital_doc")
  source_ref,         // string, nullable, unique เมื่อมีค่า (2026-12-03)
                       //   pool_excel: "{pool}/{topic_id}" · KB v1: "kb_v1/{เลขแถว}" · admin_reply: null
                       //   ใช้จับคู่ตอนนำเข้าซ้ำ กันเอกสารซ้ำ
  topic_id,           // string, nullable (2026-12-03) — topic_id ในไฟล์ Excel
  title,              // string, nullable (2026-12-03) — คอลัมน์ "หัวข้อ"
  origin,             // (2026-12-03) ที่มาของเนื้อหา: "chat" | "hospital_doc" | "web_official" | "general" | "system"
                       //   "general" และ "system" ไม่ผ่านการเรียบเรียงด้วยแบบจำลองภาษา (specs/rag_design.md ส่วนที่ 4)
  source_name,        // string, nullable (2026-12-03) — คอลัมน์ "แหล่งที่มา" เช่น "chat_log" หรือชื่อไฟล์
  source_url,         // string, nullable (2026-12-03) — ลิงก์อ้างอิง บังคับเมื่อ origin = "web_official"
  review_due,         // string "YYYY-MM-DD", nullable (2026-12-03) — วันที่ต้องตรวจซ้ำว่าข้อมูลยังจริง
  reviewer,           // string (2026-12-03) — ผู้ตรวจที่รับรองแถวนี้ในไฟล์ Excel
  kb_v1_rows,         // array[int] (2026-12-03) — เลขแถว KB v1 ที่รวมอยู่ในหัวข้อนี้ ใช้เทียบเฉลยข้อสอบ
  content_th,         // string, required — คำตอบจริง (สิ่งที่ส่งกลับให้คนไข้ ไม่ใช่สิ่งที่ embed)
  content_en,         // string, nullable — ข้อมูลจริงมีแต่ภาษาไทย ยังไม่มีคำแปลอังกฤษ (Thai-only MVP ก่อน แปลทีหลังถ้าจำเป็น)
  question_embeddings, // array[array[float]], nullable (2026-12-03) — bge-m3 ของ question_examples
                       // 1 เวกเตอร์ต่อ 1 คำถาม ลำดับเดียวกับ question_examples คะแนนของหัวข้อคือคำถามที่ใกล้ที่สุด
                       // แทน embedding_th เดิมที่เป็นค่าเฉลี่ยของทุกคำถาม: บนข้อสอบ การเฉลี่ยทำให้ Hit@1 ลดจาก
                       // 0.50 เหลือ 0.26 (specs/rag_evaluation.md ขั้น 3c) — embedding_th เลิกใช้และถูกลบตอนสร้างเวกเตอร์ใหม่
  embedding_key,      // string, nullable (2026-12-03) — ลายนิ้วมือของชื่อแบบจำลองและคำถามทุกข้อ
                       // ไม่ตรงกับคำถามปัจจุบัน = เวกเตอร์เก่า ต้องสร้างใหม่ และระบบไม่นำเอกสารนั้นไปค้น
  embedding_model,    // string, nullable (2026-12-03) — เช่น "bge-m3"
  embedded_at,        // datetime, nullable (2026-12-03)
  embedding_en,       // array[float], nullable — null ถ้า content_en เป็น null ด้วย (ยังไม่ใช้)
  reward_score,       // float, default 0 — bandit re-rank (ยังไม่มีตรรกะ)
  is_active,          // boolean, default true — นำเข้าซ้ำแล้วแถวหายไปจะถูกตั้งเป็น false ไม่ลบ
  created_at,         // datetime (2026-12-03)
  updated_at
}
// index: (pool, is_active)
// index: source_ref unique เฉพาะเอกสารที่ source_ref เป็น string (app/db_setup.py)
```

## `answer_evaluations`
```
{
  _id,
  chat_log_id,         // ref chat_log._id, required
  verdict,              // "correct" | "partial" | "wrong"
  reason,               // string, nullable
  suggested_intent,     // string, nullable
  judge_model,          // string, nullable
  prompt_version,       // string, nullable
  reviewed_by_staff,    // boolean, default false
  created_at
}
```

## `handoffs`
```
{
  _id,
  chat_log_id,              // ref chat_log._id, required
  related_appointment_id,   // ref appointments._id, nullable
  reason,                    // "low_confidence" | "user_request" | "emergency" | "negative_feedback" | "complaint" | "request_document" | "no_slot_available" | "system_error" | "feedback"
                              // (2026-12-03, v3) เพิ่ม "feedback" = ร้องเรียนหรือติจาก intent feedback (เดิม complaint)
                              // เลิกสร้าง "complaint" และ "request_document" · "user_request" เหลือเฉพาะคำขอยกเลิกนัด
                              // จาก MiniApp และ "ไปไม่ได้" จากข้อความเตือนนัด ไม่มีการขอคุยกับเจ้าหน้าที่แล้ว (intent_taxonomy.md v3)
                              // (2026-12-01) เลิกสร้าง "emergency" (ตอบ 1669 แล้วจบ) และ "no_slot_available"
                              // (ให้กลับมาลองใหม่) คงค่าไว้กันข้อมูลเก่า — specs/goal_flow_criteria.md
                              // system_error = ใหม่ (ดู specs/model_fallback.md) — เรียกบริการโมเดล (Ollama/Claude/Typhoon)
                              // (intent classifier/bge-m3/OramaCore/Typhoon 2) ไม่สำเร็จแม้ retry แล้ว
                              // ต่างจาก low_confidence (โมเดลตอบได้แต่มั่นใจต่ำ) ตรงที่ตัวระบบเองล่ม/
                              // เข้าไม่ถึง ไม่ใช่ปัญหาเนื้อหาคำตอบ
                              // no_slot_available = ใหม่ (แก้ bug จาก audit flow ทั้งระบบ) — book_reschedule_request.md
                              // ยังมี path escalate จริงเมื่อบริการเต็มทุกวันในหน้าต่างนัด (ไม่ได้ตัดกลไกนี้ออกตามที่
                              // admin_panel.md เคยเขียนผิดไว้) ค่าเดิม 6 ค่าไม่มีตัวไหนอธิบายกรณีนี้ตรงๆ
                              // ⚠️ negative_feedback = มี enum ไว้แต่**ยังไม่มี flow ไหนสร้างจริง** (เจอจาก
                              // audit flow ทั้งระบบ) — เจตนาคือผูกกับ chat_log.reward ที่เป็นลบ (สัญญาณ
                              // ไม่พอใจจากผู้ใช้) แต่ไม่มีสเปกไหนออกแบบว่าผู้ใช้ให้สัญญาณนี้ยังไง (ปุ่ม/emoji
                              // react ฯลฯ) และไม่มี logic ไหนสร้าง handoffs จาก reward ติดลบอัตโนมัติ — เก็บ
                              // enum ไว้เผื่ออนาคต ไม่ใช่ของที่ใช้งานได้จริงตอนนี้
  feedback_type,             // "negative", nullable (2026-12-03) — ใช้กับ reason="feedback" คำชมและขอบคุณไม่สร้าง handoffs
                             // ที่เก็บคำชม (positive) ยังไม่ได้กำหนด [เสนอ] รอคุยตอนแก้ goal
  status,                    // "open" | "in_progress" | "resolved"
  assigned_admin_id,         // ref admins._id, nullable
  created_at,
  acknowledged_at,           // nullable (2026-12-01) — กดรับเรื่อง ใช้วัด G4 ของ complaint (v3: feedback)
  resolved_at,               // nullable
  satisfaction               // "satisfied" | "unsatisfied", nullable (2026-12-01) — ถามครั้งเดียวหลังปิดงาน
                             // เฉพาะ request_human_agent/request_document (specs/admin_panel.md หัวข้อ 4)
                             // (2026-12-03) v3 ตัดสอง intent นี้แล้ว ฟิลด์นี้ยังไม่มีจุดใช้ รอคุยตอนแก้ goal
}
// index: (status, created_at)
```

## `admins`
```
{
  _id,
  username,        // string, unique
  password_hash,   // string
  role             // "admin" | "staff", default "staff"
}
```

## `pdpa_consents` (ใหม่ — ดู `specs/pdpa_consent.md`)
```
{
  _id,
  line_user_id,       // string, required, unique index — 1 LINE account มีได้แถวเดียว
  consented_at,       // datetime, nullable — null ถ้ายังไม่เคยตอบ หรือเคยกด "ไม่ยินยอม" (v5: ช่องจำเป็นต่อบริการ)
  model_dev_consented_at, // datetime, nullable (v5, 2026-12-01) — ช่องพัฒนาระบบ ไม่บังคับ null = ไม่ยินยอม
  consent_version,    // string เช่น "2026-10" — เผื่อข้อความ consent เปลี่ยนในอนาคต
                       // ต้องขอ consent ใหม่ถ้า consent_version ไม่ตรงกับเวอร์ชันล่าสุด
  declined_at          // datetime, nullable — เก็บไว้เผื่อผู้ป่วยกด "ไม่ยินยอม" แล้วอยากรู้ว่าเคยถามไปแล้วเมื่อไหร่
}
// index: line_user_id (unique)
```

---

## ไฟล์เก่า `schema.dbml`
เป็น MySQL/DBML ที่ไม่ตรงกับระบบจริงอีกต่อไป (ทั้งระบบย้ายมา MongoDB แล้ว) เก็บไว้เป็นประวัติการตัดสินใจเท่านั้น **อย่าอ้างอิงไฟล์นั้นตอนเขียนโค้ด ใช้ไฟล์นี้แทน**
