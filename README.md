# KMCH Backend

Backend ของระบบ LINE ของโรงพยาบาลพระจอมเกล้าเจ้าคุณทหาร (KMCH) ตอนนี้มี 1 ส่วน: **ระบบจองตรวจสุขภาพ** (Iteration 1)
หน้าเว็บอยู่อีก repo (`kmch-frontend`) ทั้งสองฝั่งคุยกันตามสัญญา API ใน `specs/checkup_api.md`

## เริ่มใช้งาน
ต้องมี Python 3.11 ขึ้นไป (MongoDB และ Redis ไม่บังคับสำหรับการลองเล่น)
```bash
python3 -m venv .venv
```
```bash
.venv/bin/python -m pip install -r requirements.txt
```
```bash
cp .env.example .env
```
แก้ `CHECKUP_ADMIN_PASSWORD` ใน `.env` แล้วรัน
```bash
.venv/bin/python -m uvicorn app.main:app --port 8010
```
- `http://localhost:8010/api/health` บอกสถานะและโหมดฐานข้อมูล
- ไม่ได้เปิด MongoDB = ใช้ฐานข้อมูลในหน่วยความจำ **ข้อมูลหายเมื่อปิดเซิร์ฟเวอร์**
- ใช้ MongoDB จริง: `docker compose up -d mongo redis` แล้วเปิดเซิร์ฟเวอร์ใหม่

เทสต์
```bash
.venv/bin/python -m pytest -q
```
```bash
CHECKUP_TEST_MONGO_URL=mongodb://localhost:27017 .venv/bin/python -m pytest tests/test_checkup_api.py -q
```
(บรรทัดหลังรันกับ MongoDB จริง ใช้ฐานข้อมูลทดสอบแยกที่ลบทิ้งเอง และรวมเทสต์จองพร้อมกัน 30 คน)

## เอกสาร
| ไฟล์ | เนื้อหา |
|---|---|
| `specs/checkup_backend.md` | **เริ่มอ่านที่นี่**: โครงสร้าง ตาราง "กติกา → โค้ด" การกันจองซ้อน ความปลอดภัย งานที่เหลือ |
| `specs/checkup_api.md` | สัญญา API กับ frontend (ต้นฉบับ; frontend มีสำเนาที่ `docs/API.md`) |
| `specs/checkup_system.md` | ภาพรวมทั้งระบบ หน้าจอ ของชั่วคราว |
| `specs/checkup_end_to_end_flow.md` | flow ตั้งแต่แอดไลน์จนชำระเงิน + swim lane |
| `specs/checkup_booking_v2.md` | กติกาการจองและประวัติการตัดสินใจ |
| `specs/checkup_data_model.md`, `schema.md` | โมเดลข้อมูลและ ER |

ถ้าพฤติกรรมผิด: แก้ข้อความในสเปกก่อน แล้วแก้โค้ดตามตาราง "กติกา → โค้ด" ใน `specs/checkup_backend.md`

## โครงสร้าง
```
app/
  main.py               จุดเริ่มของ backend ทั้งหมด
  checkup/              ส่วนจองตรวจสุขภาพ
    server.py           สร้างแอป FastAPI
    api.py              เส้นทาง HTTP + การเข้าสู่ระบบของเจ้าหน้าที่
    service.py          การทำงานที่แตะฐานข้อมูล
    db.py               ต่อฐานข้อมูล ดัชนี นาฬิกา เข้ารหัสเลขบัตร
    seed.py             ข้อมูลตั้งต้น
    holidays.py         วันหยุดราชการไทย เติมเองจากไลบรารี holidays (ปีนี้ + ปีหน้า) แก้ได้ในหน้าแอดมิน
  checkup_booking.py    กติกาการจอง (ฟังก์ชันล้วน)
  checkup_slots.py      ตารางร่างรายการตรวจ → เจาะเลือด/งดอาหาร
tests/                  เทสต์กติกาและเทสต์ทั้ง flow ผ่าน API
specs/                  สเปกและภาพ
```

## เพิ่มส่วนอื่นในอนาคต
repo นี้ตั้งใจให้เป็น backend ของทั้งระบบ ไม่ใช่เฉพาะตรวจสุขภาพ เมื่อจะเพิ่มส่วนใหม่ (เช่น แชตตอบคำถาม นัดวัคซีน เตือนนัด):
1. เขียนสเปกก่อนใน `specs/<ส่วน>_*.md` และเพิ่ม collection ใหม่ใน `schema.md`
2. สร้างแพ็กเกจของส่วนนั้น `app/<ส่วน>/` แบ่งไฟล์แบบเดียวกับ `app/checkup/` (`api.py` มี `router`, `service.py`, กติกาแยกเป็นฟังก์ชันล้วนที่เทสต์ได้โดยไม่ต้องมีฐานข้อมูล)
3. ลงทะเบียน `router` ของส่วนใหม่ในฟังก์ชัน `create_app` (`app/checkup/server.py`) เมื่อมีมากกว่าหนึ่งส่วน ให้ย้าย `create_app` และของที่ใช้ร่วมกัน (`db.py`, session ของเจ้าหน้าที่) ไปไว้ที่ `app/core/` แล้วให้ `app/main.py` เป็นผู้ประกอบ
4. path ของ API ขึ้นต้นด้วย `/api/<ส่วน>/…` เพื่อไม่ชนกับของเดิม (ของตรวจสุขภาพตอนนี้อยู่ที่ `/api/…` ตรงๆ ควรย้ายเป็น `/api/checkup/…` พร้อมแก้สัญญา API เมื่อเริ่มมีส่วนที่สอง)
5. เทสต์ของส่วนใหม่อยู่ใน `tests/test_<ส่วน>_*.py`
6. ของที่ผู้ป่วยทุกส่วนใช้ร่วมกัน (`patients`, `services`, `admins`, `pdpa_consents`) มีชุดเดียว ห้ามสร้างซ้ำในแต่ละส่วน

## ข้อควรระวัง
- ห้าม commit `.env` และโฟลเดอร์ `data/` (มีกุญแจเข้ารหัสเลขบัตรและรูปใบนัดของผู้ป่วย) ทั้งสองอยู่ใน `.gitignore` แล้ว
- ตัวตนผู้ป่วยตอนนี้เป็น header ที่ปลอมได้ ยังใช้กับผู้ป่วยจริงไม่ได้จนกว่าจะเชื่อม LINE LIFF (ดู `specs/checkup_backend.md` ข้อ 6–7)
