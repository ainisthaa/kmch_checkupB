# Spec ฝั่ง Backend: ระบบจองตรวจสุขภาพ

ภาพรวมทั้งระบบ `checkup_system.md` · ข้อตกลงกับ frontend `checkup_api.md` · flow `checkup_end_to_end_flow.md` · กติกา `checkup_booking_v2.md` · ข้อมูล `schema.md`
ถ้าพฤติกรรมฝั่งเซิร์ฟเวอร์ผิด ให้แก้ข้อความในไฟล์นี้ (หรือ `checkup_booking_v2.md` ถ้าเป็นกติกา) แล้วแก้โค้ดตามตารางข้อ 3

## 1. เทคโนโลยีและการรัน
Python 3.11 · FastAPI · MongoDB (pymongo) · Redis (session เจ้าหน้าที่ ไม่บังคับ) · `cryptography` (เข้ารหัสเลขบัตร) · `bcrypt` (รหัสผ่าน)
```bash
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn app.main:app --port 8010
.venv/bin/python -m pytest tests/test_checkup_api.py tests/test_checkup_booking.py -q
```
ค่าใน `.env` (ตัวอย่าง `.env.example`):
| ตัวแปร | ความหมาย |
|---|---|
| `CHECKUP_ADMIN_USER`, `CHECKUP_ADMIN_PASSWORD` | บัญชีเจ้าหน้าที่ที่สร้างตอนเปิดเซิร์ฟเวอร์ถ้ายังไม่มี |
| `CHECKUP_DB` | `auto` (Mongo ถ้าต่อได้ ไม่งั้นหน่วยความจำ) \| `mongo` \| `memory` |
| `MONGO_URL`, `CHECKUP_DB_NAME` | ค่าเริ่มต้น `mongodb://localhost:27017`, `kmch_chatbot` |
| `KMCH_ID_KEY` | กุญแจ Fernet ของเลขบัตร ไม่ตั้ง = สร้าง `data/checkup/id.key` (กุญแจหาย = ถอดเลขบัตรเดิมไม่ได้) |
| `CHECKUP_DATA_DIR` | ที่เก็บกุญแจและรูปใบนัด ค่าเริ่มต้น `data/checkup/` |
| `CHECKUP_CORS_ORIGINS` | ตั้งเมื่อ frontend อยู่คนละ origin เท่านั้น (คั่นด้วยจุลภาค) |

**การอยู่ร่วมกับ frontend:** ถ้ามีโฟลเดอร์ `web/dist` เซิร์ฟเวอร์จะเสิร์ฟหน้าเว็บที่ `/` ด้วย ถ้าแยก repo แล้วไม่มีโฟลเดอร์นี้ เซิร์ฟเวอร์จะเป็น API อย่างเดียว
แนะนำให้ใช้งานจริงแบบ **origin เดียวกัน** (reverse proxy ส่ง `/api` มา backend) เพราะ cookie ของเจ้าหน้าที่เป็น `samesite=lax`

## 2. โครงสร้าง
| ไฟล์ | หน้าที่ |
|---|---|
| `app/checkup_booking.py` | กติกาการจอง ฟังก์ชันล้วน ไม่แตะฐานข้อมูล (ทดสอบง่าย) |
| `app/checkup_slots.py` | ตารางร่างรายการตรวจ → เจาะเลือด/งดอาหาร (`ITEM_FLAGS`, `PACKAGES`) ใช้เป็นข้อมูลตั้งต้นเท่านั้น |
| `app/checkup/db.py` | ต่อฐานข้อมูล สร้างดัชนี นาฬิกาเวลาไทย (`now`, `set_now` สำหรับเทสต์) เข้ารหัส/ตรวจเลขบัตร |
| `app/checkup/seed.py` | ข้อมูลตั้งต้น (ไม่ทับค่าที่แอดมินแก้แล้ว) |
| `app/checkup/holidays.py` | วันหยุดราชการไทย: `default_holidays` = ไลบรารี `holidays` (ปีนี้ + ปีหน้า, หมวด public + government, ไม่รวมวันแรงงาน, เฉพาะวันธรรมดา) รวมกับรายการที่ตรวจด้วยมือ `TH_HOLIDAYS`; `sync_holidays` เติมวันที่ขาดลง `booking_configs.holidays` ตอนเริ่มระบบและวันละครั้ง (`service.load_config`) ไม่ลบ และไม่ใส่วันที่เจ้าหน้าที่ลบ (`holidays_removed`) กลับ |
| `app/checkup/service.py` | การทำงานทั้งหมดที่แตะฐานข้อมูล โยน `BookingError(code)` เมื่อไม่ผ่าน |
| `app/checkup/api.py` | เส้นทาง HTTP แปลงข้อมูลเข้า/ออก ตรวจตัวตน session เจ้าหน้าที่ |
| `app/checkup/server.py` | สร้างแอป (`create_app(database)` ใช้ในเทสต์) |

ลำดับการทำงานของคำขอ: `api.py` (ตรวจตัวตน + แปลงข้อมูล) → `service.py` (โหลดสถานะจากฐานข้อมูล) → `checkup_booking.py` (ตัดสินตามกติกา) → `service.py` (เขียนผล)

## 3. กติกา → โค้ด
| กติกา | อยู่ที่ |
|---|---|
| วันทำการ วันหยุด วันปิด | `checkup_booking.py: is_working_day` (วันหยุดจาก `booking_configs.holidays`, วันปิดจาก `booking_day_overrides`) |
| ตัดรอบ 16:00 + 2 วันทำการ | `checkup_booking.py: booking_day, first_bookable_day, is_bookable_day` |
| ความจุช่วง / เพดานเจาะเลือด / ปรับเฉพาะวัน | `checkup_booking.py: capacity, remaining` |
| 5 วัน เช้า/บ่าย ว่างหรือเต็ม | `checkup_booking.py: day_options` → `service.py: days_for` |
| ต้องงดอาหารเลือกได้แค่เช้า | `checkup_booking.py: day_options, make_hold` (รหัส `fasting_am_only`) |
| กันที่นั่ง 15 นาทีคงที่ | `service.py: hold` (อายุจาก `booking_configs.hold_ttl_minutes`) |
| ยืนยัน → `pending_staff` | `service.py: confirm` |
| 1 นัดต่อคนต่อบริการ | ดัชนี `one_active_booking` (`db.py`) + `checkup_booking.py: has_active_booking` |
| เจ้าหน้าที่ยืนยัน + ใบนัด | `service.py: staff_confirm` |
| ยกเลิกได้ก่อนเวลาเริ่มช่วง / งานยกเลิก MEDHIS | `checkup_booking.py: can_cancel` · `service.py: cancel, mark_medhis_canceled` |
| เจาะเลือด/งดอาหารของผู้ป่วย | `service.py: booking_needs, selected_packages, needs_of` (อ่านจาก `checkup_items`) |
| จองโดยไม่มีแพ็กเกจได้ ถือว่าเจาะเลือด + งดอาหาร (2026-12-19) | `service.py: booking_needs, NO_PACKAGE_NEEDS_BLOOD, NO_PACKAGE_NEEDS_FASTING` |
| ข้อความผิดพลาดภาษาไทย | `service.py: MESSAGES` |
| ลำดับ: คัดกรองก่อน → consent ครั้งแรก → ตัวตน | `service.py: new_screening_session, give_consent, register` · `api.py: me` บอกสถานะให้ frontend |
| ตัวตน: HN ก่อน ไม่มีจึงเป็นชื่อ/เบอร์/เลขบัตร | `service.py: register` (HN ไม่ได้ตรวจกับ MEDHIS) · เลขบัตร `db.py: valid_thai_id` |
| ตรวจค่าตั้งค่าจากแอดมิน | `service.py: update_config, set_override` |

## 4. การกันจองซ้อน (ส่วนที่ห้ามแก้โดยไม่เข้าใจ)
- ที่นั่งเก็บใน `seat_claims` ทีละเอกสาร: ที่นั่ง `S01…S<ความจุ>` และโควตาเจาะเลือดของช่วงที่มีเพดาน `B1…B<เพดาน>`
- ดัชนีไม่ซ้ำ `(service_id, date, session, slot_key)` ทำให้สองคำขอพร้อมกันได้ช่องเดียวกันไม่ได้ โค้ดแค่ลอง insert ทีละช่องจนสำเร็จ (`service.py: _insert_first`) หมดช่อง = เต็ม
- นัดที่ต้องเจาะเลือดในช่วงบ่ายถือ 2 เอกสาร (ที่นั่ง + โควตา) ผูกกันด้วย `claim_id` ถ้าได้ที่นั่งแต่ไม่ได้โควตา จะคืนที่นั่ง
- ที่กันไว้ (`status: held`) มี `expires_at` (เวลาไทย ใช้ตัดสิน) และ `expires_utc` (ให้ TTL index ลบ) โค้ดลบที่หมดอายุเองก่อนคิดทุกครั้ง ไม่พึ่ง TTL
- **ยืนยัน** (`service.py: confirm`) เปลี่ยนที่นั่งจาก `held` เป็น `confirming` ด้วย `find_one_and_update` ก่อนทำอย่างอื่น จึงมีคำขอเดียวที่ได้ที่นั่งนั้น ถ้าผู้ป่วยกดซ้ำ คำขอที่สองได้ `confirm_in_progress` หรือนัดเดิม และไม่ลบที่นั่งของคำขอแรก (แก้ 2026-12-19: เดิมคำขอที่สองชน `one_active_booking` แล้วลบเอกสารตาม `claim_id` ที่ใช้ร่วมกัน นัดจึงไม่มีที่นั่ง) `confirming` ถือว่าไม่ว่างเหมือน hold และมีอายุ 2 นาที (`CONFIRM_GRACE`) ถ้าคำขอตายกลางทาง
- ยืนยันแล้วเอกสารเปลี่ยนเป็น `booked` และผูก `request_id` · ยกเลิกนัด `pending_staff` = ลบเอกสารตาม `request_id` ที่นั่งว่างทันที · ยกเลิกนัด `confirmed` = เอกสารยังอยู่ (ตั้ง `waiting_medhis_cancel`) จนเจ้าหน้าที่กด "ยกเลิกใน MEDHIS แล้ว" จึงลบ (2026-12-12)
- **ลดความจุภายหลัง** ไม่ไล่คนที่จองแล้ว แต่จะไม่รับเพิ่มจนจำนวนต่ำกว่าความจุใหม่

## 5. ข้อมูล
ดู `schema.md` หัวข้อ `patients`, `screening_sessions`, `package_screenings`, `health_packages`, `checkup_items`, `booking_configs`,
`booking_day_overrides`, `seat_claims`, `appointment_requests`, `line_outbox`, `admins`, `pdpa_consents` · ER: `checkup_er_1_screening.png`, `checkup_er_2_booking.png`

**ฐานข้อมูลร่วมกับเว็บคัดกรองของทีมเพื่อน:** เพื่อนเขียนได้เฉพาะ `package_screenings` (`session_token`, `external_package_code`, `screened_at`)
ต้องสร้างบัญชี MongoDB ของเพื่อนที่มีสิทธิ์เฉพาะ collection นั้น เพื่อไม่ให้เห็น `patients`

## 6. ความปลอดภัยและข้อมูลส่วนบุคคล
- เลขบัตรประชาชน: ตรวจเลขตรวจสอบ เข้ารหัสก่อนเก็บ ไม่บันทึกลง log · API ผู้ป่วยไม่เคยส่งเลขบัตรกลับ · แอดมินเห็นเต็มเฉพาะหน้ารายละเอียด
- รูปใบนัด: เก็บใน `data/checkup/slips/` ชื่อไฟล์ = id ของนัด (ไม่ใช้ชื่อไฟล์จากผู้อัปโหลด) รับเฉพาะ JPEG/PNG ≤ 5 MB เปิดได้เฉพาะเจ้าของนัดหรือเจ้าหน้าที่
- เจ้าหน้าที่: รหัสผ่าน bcrypt · ตอบข้อความเดียวกันเมื่อชื่อหรือรหัสผิด · session สุ่ม 32 ไบต์ อายุ 8 ชม.
- **ยังไม่ปลอดภัยพอสำหรับใช้จริง:** ตัวตนผู้ป่วยเป็น header ที่ปลอมได้ (ข้อ 7.1) และยังไม่มีการจำกัดจำนวนครั้งที่ลองเข้าสู่ระบบ

## 7. งานที่เหลือฝั่ง backend
1. ตรวจ LIFF ID token แทน header `X-Line-User-Id` (`api.py: line_id`)
2. ลบ `POST /screening/mock` และ `GET /screening/catalog` เมื่อเว็บคัดกรองจริงเขียนฐานข้อมูลเอง
3. ส่งข้อความ/รูปใบนัดเข้า LINE จริง (ตอนนี้เก็บใน `line_outbox`); รูปต้องมี URL แบบ HTTPS
4. วันหยุดนักขัตฤกษ์: ระบบเติมเองแล้ว (ดูตารางไฟล์) ที่ยังต้องทำมือ: วันหยุดพิเศษที่ ครม. ประกาศหลังไลบรารีออกรุ่นล่าสุด วันพืชมงคลของปีถัดไป และวันที่โรงพยาบาลหยุดเอง — อัปเดตไลบรารี (`pip install -U holidays`) หรือเพิ่มในหน้าตั้งค่า
5. จำกัดจำนวนครั้งเข้าสู่ระบบผิด และบันทึกการกระทำของเจ้าหน้าที่ (audit log)
6. รวมเข้ากับ `app/main.py` ของระบบแชตบอตเมื่อถึงเวลา (ตอนนี้เป็นแอปแยก `app.checkup.server:app`)

## 8. เทสต์
| ไฟล์ | ครอบคลุม |
|---|---|
| `tests/test_checkup_booking.py` (21) | กติกา: ตัดรอบ วันทำการ ความจุ เพดานเจาะเลือด งดอาหาร ล็อก 15 นาที ยกเลิก หลายบริการ |
| `tests/test_checkup_api.py` (16) | ทั้ง flow ผ่าน HTTP ด้วยฐานข้อมูลในหน่วยความจำและนาฬิกาที่กำหนดเอง: ลงทะเบียน แพ็กเกจ 50 ปีขึ้นไป จอง จองโดยไม่มีแพ็กเกจ เต็ม ล็อกหมดอายุ กดยืนยันซ้ำ ยืนยัน + ใบนัด ยกเลิก งาน MEDHIS ตั้งค่า |
| `tests/test_checkup_slots.py` (24) | รุ่นสล็อต 10 นาทีเดิม (เก็บไว้เทียบ ไม่ได้ใช้ในระบบ) |

### ทดสอบกับ MongoDB จริง (2026-12-10, MongoDB 7.0.43 ผ่าน `docker compose up -d mongo redis`)
```bash
CHECKUP_TEST_MONGO_URL=mongodb://localhost:27017 .venv/bin/python -m pytest tests/test_checkup_api.py -q
```
- แต่ละเทสต์สร้างฐานข้อมูลชื่อ `kmch_checkup_test_<สุ่ม>` แล้วลบทิ้งเมื่อจบ ไม่แตะ `kmch_chatbot`
- ผล: ผ่าน 9 ข้อ (8 ข้อเดิม + `test_concurrent_holds_never_overbook` ที่รันได้เฉพาะกับ MongoDB จริง)
- เทสต์จองพร้อมกัน: 30 คนกดช่วงบ่ายวันเดียวกันพร้อมกัน → ได้ไม่เกิน 10 ที่นั่ง เจาะเลือดไม่เกิน 5 ไม่มีที่นั่งซ้ำ รันซ้ำ 15 รอบ ผ่านทุกรอบ
- ข้อมูลอยู่ครบหลังปิดเปิดเซิร์ฟเวอร์ (ตรวจผ่านหน้าเว็บ)
- ตรวจในฐานข้อมูลจริงแล้ว: ดัชนี `seat_unique` (unique), `hold_ttl_utc` (TTL), `one_active_booking` (unique + partial), `line_user_id_unique` (unique + partial),
  `screening_sessions.token` (unique), `booking_configs.service_id` (unique) ถูกสร้างครบ · เลขบัตรใน `patients.national_id_enc` เป็นข้อความเข้ารหัส ไม่มีเลขจริงในเอกสาร
- หลังเหตุการณ์ดิสก์เต็มและบังคับปิด Docker (2026-12-10): MongoDB กู้ตัวเองได้ `knowledge_base` 324 แถวใน `kmch_chatbot` อยู่ครบและ `validate` ผ่าน
  รันเทสต์ซ้ำผ่าน 9 ข้อ และเทสต์จองพร้อมกันผ่านอีก 5 รอบ

เซิร์ฟเวอร์พัฒนาใช้ฐานข้อมูล `kmch_checkup_dev` (ตั้งที่ `CHECKUP_DB_NAME` ใน `.env`) เพื่อไม่ให้ข้อมูลตั้งต้นและบัญชีทดสอบไปปนกับ `kmch_chatbot`
ที่มีฐานความรู้จริงอยู่ ถ้าจะรวมเป็นฐานเดียวให้ลบบรรทัดนั้น
