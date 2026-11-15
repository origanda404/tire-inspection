# ทดสอบเวลารับแสงบน Pi

รุ่นนี้เพิ่ม Auto/Manual, ExposureTime หน่วยไมโครวินาที และ AnalogueGain ในหน้าเว็บ เมื่อกดใช้ค่ากล้องจะเริ่มใหม่สั้น ๆ และใช้ค่ากับภาพถัดไปทั้ง preview/capture ทุกผู้ใช้ ค่าจริงแสดงใต้ตัวควบคุมและบันทึกใน metadata ภาพพร้อมค่าที่ร้องขอ Reconnect รักษาค่า แต่เปิดโปรแกรมใหม่กลับ Auto

## อัปเดตผ่าน SSH

หยุด server เดิมด้วย Ctrl+C รันทีละบรรทัดใน SSH terminal เดียวกัน ใช้ commit SHA ที่ยืนยันในข้อความส่งงานแทน COMMIT_SHA พื้นที่ใหม่เก็บโค้ดและข้อมูลทดสอบแยกจากของเดิม ใช้ Python ของ .venv-ui เดิม ไม่ติดตั้งแพ็กเกจ

```sh
cd /home/evminburi/tire-inspection-ui
```
```sh
git fetch origin camera-review-fixes-2026-11-14
```
```sh
EXPOSURE_DIR=$(mktemp -d "$HOME/tire-exposure-XXXXXX")
```
```sh
git worktree add --detach "$EXPOSURE_DIR/code" COMMIT_SHA
```
```sh
cd "$EXPOSURE_DIR/code"
```
```sh
mkdir "$EXPOSURE_DIR/data"
```
```sh
/home/evminburi/tire-inspection-ui/.venv-ui/bin/python -B scripts/check-field-ui.py
```

ไปต่อเมื่อ packages ทุกตัว ok และ model_load passed หากไม่ผ่านเก็บ error ก่อน ไม่อัปเกรด environment

```sh
/home/evminburi/tire-inspection-ui/.venv-ui/bin/python -B -m field_app.server --lan-ip 192.168.1.143 --data-dir "$EXPOSURE_DIR/data"
```

เปิด http://192.168.1.143:8765 จาก LAN แล้ว Ctrl+Shift+R หาก IP Pi เปลี่ยนให้ใช้ IPv4 ปัจจุบันแทน เก็บ path ที่ server แสดงไว้ กลับรุ่นเดิมโดย Ctrl+C แล้วรันคำสั่งเดิมจากโฟลเดอร์และ data path เดิม

## เปรียบเทียบ

1. แสง/ระยะ/การเคลื่อนไหวเท่าเดิม ถ่าย Auto เป็นฐาน ทั้งวัตถุหยุดนิ่งและเคลื่อนที่
2. เปิดตัวควบคุมรับแสง เลือก Manual: 4000 us (1/250 วินาที), gain 1 แล้วกดใช้ค่า ตรวจค่าจริงใต้ตัวควบคุม
3. ถ่ายซ้ำ แล้วลอง 2000 us (1/500 วินาที) หากภาพมืดเพิ่มแสงก่อนเพิ่ม gain เพราะ gain เพิ่ม noise
4. เทียบภาพบันทึกขนาดเต็ม ไม่ตัดสินจาก thumbnail อย่างเดียว เก็บภาพ/metadata คู่กัน และบันทึกแสง ระยะ ความเร็วโดยประมาณ
5. สลับกลับ Auto ทดสอบ reconnect, ถ่ายภาพ และ export เพื่อยืนยันวงจรใช้งาน

ค่า API จำกัด 1–66666 us และ gain 1–32 พร้อมตรวจช่วงที่กล้องรองรับ ค่าที่ไม่รองรับถูกปฏิเสธก่อนปิดกล้อง ค่าจริงอาจต่างเล็กน้อยตาม sensor หาก restart ล้มเหลว reconnect จะใช้ค่าร้องขอก่อนหน้า

เวลารับแสงสั้นลงช่วยลด motion blur แต่ไม่แก้โฟกัสผิดหรือความหน่วงเครือข่าย อัตราเฟรมเป้าหมายยัง 15fps ไม่รับประกันว่าจะคมเมื่อแสงน้อย ยังต้องทดสอบกล้องจริง

ตรวจบน Windows: Python 26 tests, UI 6 cases, model hashes และ syntax ผ่าน ไม่มีการเปลี่ยนโมเดล/threshold/requirements ผลนี้ไม่รับรองผลบน Pi
