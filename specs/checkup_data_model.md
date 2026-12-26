# โมเดลข้อมูลจองตรวจสุขภาพ v2 (ข้อเสนอ — ใส่ใน schema.md แล้ว ยังไม่มีโค้ดใช้)

ฐานข้อมูลจริงคือ MongoDB (`schema.dbml` เลิกใช้แล้ว) ตรรกะ: `app/checkup_booking.py`

## 1. ER

```mermaid
erDiagram
    patients ||--o{ screening_sessions : "patient_id"
    screening_sessions ||--o{ package_screenings : "session_token"
    health_packages ||--o{ package_screenings : "external_package_code"
    health_packages }o--o{ checkup_items : "item_codes[] (embed)"
    services ||--o{ health_packages : "service_id"
    services ||--|| booking_configs : "service_id"
    services ||--o{ booking_day_overrides : "service_id"
    services ||--o{ seat_claims : "service_id"
    services ||--o{ appointment_requests : "service_id"
    patients ||--o{ seat_claims : "patient_id"
    patients ||--o{ appointment_requests : "patient_id"
    seat_claims ||--o| appointment_requests : "request_id (เมื่อยืนยัน)"
    package_screenings }o--o| appointment_requests : "booked_appointment_request_id"
```
(อัปเดต 2026-12-10 ตาม flow ใหม่) ภาพแบบ Chen ขาวดำ 2 ภาพ: `checkup_er_1_screening.png` (ตัวตน คัดกรอง แพ็กเกจ รายการตรวจ) และ
`checkup_er_2_booking.png` (การจอง ที่นั่ง ค่าตั้งค่า) สร้างจาก `presentation/intent_flows/er_checkup.py` — เป็น ER ของ Iteration 1
(ตรวจสุขภาพ) เท่านั้น ER 4 ภาพของทั้งระบบในบทที่ 3 (`thesis/ch3/dg/er.py`) ยังไม่ได้แก้

## 2. แพ็กเกจกับรายการตรวจ (คำถามหลัก)

**แนะนำ: 2 collection + ฝัง array ของรหัสรายการไว้ในแพ็กเกจ** (ไม่ต้องมีตารางกลาง `package_items`)

```
checkup_items {                 // ใหม่ — รายการตรวจ 1 แถว = 1 รายการ
  _id,
  code,             // string, unique  เช่น "FBS", "EKG"  (ใช้อ้างจากแพ็กเกจ/นัด)
  name_th, name_en,
  needs_blood,      // boolean, required
  requires_fasting, // boolean, required
  fasting_hours,    // int, nullable — ชั่วโมงที่ต้องงด (ไว้สร้างข้อความเตือน; null ถ้าไม่งด)
  price,            // decimal, nullable — ราคาแยกรายการ (ซื้อเพิ่มนอกแพ็กเกจ)
  is_active,
  confirmed_by_nurse_at // datetime, nullable — ร่างจนกว่าพยาบาลยืนยัน
}

health_packages {               // ของเดิม + 2 field
  ... (เดิม: package_name_th, price, service_id, external_package_code, aliases, ...)
  item_codes,       // array[string] — ใหม่ เช่น ["PHYSICAL","CXR","FBS",...] อ้าง checkup_items.code
  needs_blood,      // boolean — ใหม่ (denormalize = OR ของรายการ คำนวณใหม่ทุกครั้งที่แก้ item_codes
  requires_fasting  //            หรือแก้ checkup_items) อ่านเร็ว ไม่ต้อง join
}
```

เหตุผลที่ฝัง array แทนตารางกลาง:
- แพ็กเกจมีไม่กี่ตัว แก้นานๆ ครั้ง อ่านบ่อย (ทุกครั้งที่คนจอง) → อ่านเอกสารเดียวจบ
- Mongo ไม่มี join ที่ถูก ตารางกลางจะต้อง query 2 รอบ
- ความสัมพันธ์จริงเป็น many-to-many แต่ฝั่ง "แพ็กเกจ → รายการ" เป็นทิศทางเดียวที่ใช้ ฝั่งกลับ ("รายการนี้อยู่ในแพ็กเกจไหน") ใช้แค่หน้าแอดมิน query `item_codes` ด้วย index ก็พอ
- ถ้าอนาคตแพ็กเกจเยอะ/ต้องมีจำนวนต่อรายการ (เช่น x2) ค่อยเปลี่ยนเป็น array ของ `{code, qty}`

ฝั่งเพื่อนส่งมาแค่ id แพ็กเกจ → ใช้ `health_packages.external_package_code` ที่มีอยู่แล้ว ไม่ต้องเพิ่มอะไร
(webhook `packages: ["PKG_30_39"]` → หา `health_packages` → ได้ `item_codes` และ flag ทันที)

**ผู้ป่วยเลือกรายการเองหลังได้แพ็กเกจ (ตาม flow: "เลือกได้ว่าจะตรวจรายการไหนบ้าง")** → นัดเก็บ `item_codes` ที่เลือกจริงไว้เป็น snapshot และคำนวณ `needs_blood/needs_fasting` จากรายการเหล่านั้น (`needs_from_items`) ไม่ใช้ flag ของแพ็กเกจตรงๆ

## 3. collection ใหม่ที่ระบบจองต้องการ

```
booking_configs {               // ตั้งค่าต่อบริการ (หน้าแอดมินแก้) = BookingConfig ในโค้ด
  service_id (unique),
  sessions: [ {name:"AM", start:"08:30", capacity:10, blood_max:null},
              {name:"PM", start:"13:00", capacity:10, blood_max:5} ],
  days_shown:5, day_cutoff:"16:00", min_lead_working_days:2, hold_ttl_minutes:15
}

booking_day_overrides { service_id, date, closed, am_capacity, pm_capacity, pm_blood_max }  // = DayOverride
// นักขัตฤกษ์: ใช้ collection holidays (หรือ booking_day_overrides.closed) ตัวเดียวกันทุกบริการ

seat_claims {                   // ใหม่ — 1 แถว = 1 ที่นั่งที่ถูกล็อก/จอง (แทน counter)
  _id,
  service_id, date, session, seat_no,   // unique index (service_id, date, session, seat_no)
  patient_id, needs_blood,
  status,           // "held" | "confirming" (กำลังยืนยัน, ชั่วคราว) | "booked"
  expires_at,       // เฉพาะ held → TTL index ลบเอง (ที่นั่งว่างอัตโนมัติ)
  request_id        // เมื่อ booked → appointment_requests._id
}
```

### กันจองซ้อนด้วย unique index (แทน counter)
- ความจุ N ที่นั่ง = เลข `seat_no` 1..N ต่อ (วัน, ช่วง)
- ล็อก/จอง = `insert` แถวด้วย `seat_no` ที่ยังว่าง ถ้าชน unique index (คนอื่นได้ก่อน) ลองเลขถัดไป หมดเลข = เต็ม → ฐานข้อมูลการันตีไม่มีใครได้ที่เดียวกัน ไม่ต้องมี transaction
- เพดานเจาะเลือดช่วงบ่าย (≤5): คนเจาะเลือดใช้เลข 1..`blood_max` เท่านั้น ส่วนคนไม่เจาะเลือดเริ่มจากเลขสูงสุดลงมา → รวมไม่เกิน N และเจาะเลือดไม่เกิน 5 โดยไม่ต้องมี counter แยก
- ล็อกหมดอายุ: แถว `held` ถูก TTL ลบ → เลขว่างเอง (TTL ของ Mongo ลบช้าได้ถึง ~1 นาที จึงนับเฉพาะ `expires_at > now` ตอนตรวจ)
- ลดความจุภายหลังไม่ไล่คนเดิมออก (เลขเกิน N ที่มีอยู่คงไว้ แต่ไม่รับเพิ่ม)
- ผลข้างเคียง: ตรรกะใน `checkup_booking.py` (นับเฉยๆ) ยังใช้ได้สำหรับ "แสดง 5 วัน ว่าง/เต็ม" (อ่านอย่างเดียว) ส่วนการล็อก/จองจริงใช้ insert ข้างบน

## 4. ที่ต้องแก้ในของเดิม

| ของเดิม | แก้อะไร |
|---|---|
| `health_packages` | เพิ่ม `item_codes`, `needs_blood`, `requires_fasting` |
| `package_screenings` | ไม่ต้องแก้ (เก็บ `health_package_id` ที่คนไข้ได้) ใช้เป็น "ระบบจำแพ็กเกจที่สนใจ" ตอนเลื่อนนัดได้เลย |
| `appointment_requests` | เพิ่ม `session` ("AM"/"PM"), `item_codes`, `needs_blood`, `needs_fasting`; `requested_datetime` ใช้แค่วัน + เวลาเริ่มช่วง (08:30/13:00); `status` เพิ่ม `"canceled"`; เพิ่ม `canceled_at`, `cancel_reason`, `cancel_hours_before`, `wants_reschedule` (แทน `CancelRecord`) |
| `services` | `booking_window_days` (14 วัน) ไม่ใช้กับตรวจสุขภาพ (ใช้ `days_shown`/เส้นตายใน `booking_configs` แทน) |
| สูตร `booked_count` ใน `book_reschedule_request.md` | นับจาก `appointments` (MEDHIS) ใช้กับตรวจสุขภาพไม่ได้ → ใช้ `seat_claims` เป็นแหล่งความจริงของบริการนี้ |
| `app/checkup_slots.py` ของเดิม | `ITEM_FLAGS`/`PACKAGES` ที่ฮาร์ดโค้ดต้องเลิก อ่านจาก `checkup_items`/`health_packages` แทน (ฟังก์ชันรับ catalog เป็นพารามิเตอร์) |

## 5. อัปเดต 2026-12-05 (flow ใหม่ ดู `checkup_end_to_end_flow.md`)
ประเด็นที่เคยค้างในหัวข้อนี้ตัดสินใจแล้ว:
1. ยกเลิกนัดตรวจสุขภาพ: คนไข้ยกเลิกเองทันที ไม่ผ่าน `cancel_appointment.md`; ถ้ายกเลิกหลังเจ้าหน้าที่ยืนยัน ตั้ง `medhis_cancel_needed` และกันที่นั่งไว้ (`seat_claims.waiting_medhis_cancel`) จนเจ้าหน้าที่ยกเลิกใน MEDHIS (2026-12-12)
2. ยังต้องคีย์เข้า MEDHIS: เจ้าหน้าที่ทำนัดและส่งใบนัด JPEG ผ่านหน้าแอดมิน → `status`: `pending_staff` → `confirmed`
3. `appointment_requests.status` ของตรวจสุขภาพ: `pending_staff` / `confirmed` / `canceled`
4. ราคา: อยู่ที่ `service_prices` ที่เดียว (`checkup_items.service_price_id`)

เพิ่มเติมจาก flow ใหม่:
- `patients` (แก้ 2026-12-10): ผู้ป่วยให้ `hn` ก่อน (`identity_method = "hn"`) ถ้าไม่มี HN จึงให้ `full_name`, `phone`, `national_id_enc` (เข้ารหัส, `identity_method = "id_card"`) เลข HN ที่ผู้ป่วยกรอกเองยังไม่ได้ตรวจกับ MEDHIS
- `screening_sessions` (ใหม่; แก้ 2026-12-10): รหัสสุ่ม ↔ `line_user_id` เราเขียน เก็บถาวร คัดกรองทำก่อนลงทะเบียน `patient_id` จึงว่างได้และเติมย้อนหลังตอนลงทะเบียนใน mini app
- `pdpa_consents`: บันทึกเมื่อผู้ป่วยกดยินยอมครั้งแรกที่เปิด mini app (ไม่ใช่ก่อนคัดกรอง)
- `package_screenings`: เว็บเพื่อนเขียนเอง (`session_token`, `external_package_code`, `screened_at`) เราเติมฟิลด์จับคู่ตอนเปิดริชเมนู
- `appointment_requests`: เพิ่ม `slip_image`, `slip_sent_at`, `medhis_cancel_needed`, `medhis_canceled_at`
- `booking_configs`: `min_lead_working_days` แทนเส้นตายจอง/ยกเลิก
- ER เพิ่ม: `patients ||--o{ screening_sessions`, `screening_sessions ||--o{ package_screenings` (ผ่าน `session_token`)
