# ทดสอบรุ่นล่าสุดบน Pi ผ่าน LAN — 15 พฤศจิกายน 2026

เอกสารนี้ใช้กับรุ่น LAN บน branch `camera-review-fixes-2026-11-14` ใน `origanda404/tire-inspection` ใช้ SHA เต็มที่ยืนยันส่งสำเร็จในแชต รุ่น `d514a75` เดิมยังไม่มี LAN

## สิ่งที่เตรียมและสิ่งที่จะคงเดิม

- SSH เข้า Pi และเปิดโฟลเดอร์ `~/tire-inspection-ui` ตามภาพเครื่องของผู้ใช้
- ต้องมี environment UI ที่ใช้งานได้อยู่แล้ว ตัวอย่าง `.venv-ui/bin/python` ต้องตรวจจริง หากอยู่ที่อื่นให้แก้ UI_PY เป็น absolute path ของ environment UI เท่านั้น
- หยุด UI เดิมด้วย Ctrl+C และปิด rpicam-hello/rpicam-still ก่อน ไม่ใช้สองโปรแกรมควบคุมกล้องพร้อมกัน
- ไม่มี pip install/upgrade, apt, การคัดลอก venv, reset, clean หรือแก้ .venv โมเดล ขั้นตอนใหม่ใช้ worktree/data ใหม่ ไม่ใช้ SQLite เดิม
- ไม่มีระบบบัญชีในรุ่นนี้ เครื่องที่เข้าถึงพอร์ตได้ใน LAN สามารถดูและสั่งตรวจได้ ใช้ใน LAN ที่ไว้ใจและควบคุมทีละคน

## 1. ตรวจตำแหน่งและ IP

```bash
cd ~/tire-inspection-ui
pwd
git status --short
git remote -v
hostname -I
ls -l .venv-ui/bin/python
```

เลือก IPv4 ของ Pi ที่อยู่ LAN เดียวกับคอม เช่น 192.168.1.25 (ตัวอย่าง ไม่ใช่ IP ที่ยืนยันแล้ว) รองรับ 10/8, 172.16/12, 192.168/16 ไม่ใช้ 127.0.0.1 หรือ 0.0.0.0 เป็น LAN_IP ถ้าไม่พบ UI Python ให้หยุดส่งข้อความ error ไม่ติดตั้งลง environment โมเดล

## 2. อัปเดตไป worktree ใหม่ ตรวจและเปิด server

แก้ EXPECTED_SHA เป็น SHA เต็มจากแชต และ LAN_IP เป็น IP ของ Pi ก่อนคัดลอกทั้งบล็อก:

```bash
bash <<'BASH'
set -euo pipefail
cd "$HOME/tire-inspection-ui"
OLD_UI=$(pwd -P)
UI_PY="$OLD_UI/.venv-ui/bin/python"
BRANCH=camera-review-fixes-2026-11-14
EXPECTED_SHA='แทนด้วย_COMMIT_SHA_40_ตัวจากแชต'
LAN_IP='แทนด้วย_IPv4_ของ_Pi'
REMOTE=$(git remote get-url origin)
case "$REMOTE" in
  https://github.com/origanda404/tire-inspection.git|https://github.com/origanda404/tire-inspection|git@github.com:origanda404/tire-inspection.git) ;;
  *) echo "หยุด: origin ไม่ตรง repository"; exit 1 ;;
esac
[ -x "$UI_PY" ] || { echo "หยุด: ไม่พบ UI Python ที่ $UI_PY"; exit 1; }
export PYTHONDONTWRITEBYTECODE=1
"$UI_PY" -c 'import sys; assert sys.prefix != sys.base_prefix; print("UI environment:",sys.prefix)'
ip -4 -o addr show | awk '{print $4}' | cut -d/ -f1 | grep -Fx -- "$LAN_IP" >/dev/null || {
  echo "หยุด: LAN_IP ไม่ใช่ IPv4 ของเครื่องนี้"; exit 1;
}
git fetch origin "refs/heads/$BRANCH:refs/remotes/origin/$BRANCH"
ACTUAL=$(git rev-parse "refs/remotes/origin/$BRANCH^{commit}")
[ "$ACTUAL" = "$EXPECTED_SHA" ] || { echo "หยุด: SHA ไม่ตรง ($ACTUAL)"; exit 1; }
TRIAL_ROOT=$(mktemp -d "$HOME/tire-lan-trial-XXXXXX")
echo "พื้นที่ทดสอบ: $TRIAL_ROOT"
"$UI_PY" -m pip freeze > "$TRIAL_ROOT/ui-packages.before.txt"
git worktree add --detach "$TRIAL_ROOT/code" "$ACTUAL"
mkdir "$TRIAL_ROOT/data"
cd "$TRIAL_ROOT/code"
"$UI_PY" scripts/check-field-ui.py > "$TRIAL_ROOT/preflight.json"
"$UI_PY" - "$TRIAL_ROOT/preflight.json" <<'PY'
import json, sys
r=json.load(open(sys.argv[1],encoding='utf-8'))
assert all(p['ok'] for p in r['packages'].values()), r
assert r['model_load'].startswith('passed'), r
print('Preflight passed')
PY
"$UI_PY" -m pip freeze > "$TRIAL_ROOT/ui-packages.after-preflight.txt"
cmp "$TRIAL_ROOT/ui-packages.before.txt" "$TRIAL_ROOT/ui-packages.after-preflight.txt"
printf '%s\n' "$UI_PY" > "$TRIAL_ROOT/ui-python.txt"
printf '%s\n' "$ACTUAL" > "$TRIAL_ROOT/commit.txt"
printf '%s\n' "$LAN_IP" > "$TRIAL_ROOT/lan-ip.txt"
{
  printf '#!/usr/bin/env bash\nset -euo pipefail\n'
  printf 'cd -- %q\n' "$TRIAL_ROOT/code"
  printf 'export PYTHONDONTWRITEBYTECODE=1\n'
  printf 'exec %q -m field_app.server --lan-ip %q --data-dir %q\n' "$UI_PY" "$LAN_IP" "$TRIAL_ROOT/data"
} > "$TRIAL_ROOT/run-trial.sh"
echo "ข้อมูลทดสอบ: $TRIAL_ROOT/data"
echo "เปิดซ้ำ: bash $TRIAL_ROOT/run-trial.sh"
echo "เปิดเว็บ: http://$LAN_IP:8765"
bash "$TRIAL_ROOT/run-trial.sh"
BASH
```

เมื่อ preflight ไม่ผ่านจะหยุด โดยเก็บไฟล์ preflight.json ในพื้นที่ใหม่ไว้ให้ตรวจ ไม่มีการติดตั้งแก้ให้อัตโนมัติ `git fetch` และ worktree add เพิ่ม Git metadata/objects ไม่สลับหรือแก้ไฟล์ใน checkout เดิม ไม่ต้อง stash งานเดิม

## 3. เปิดเว็บจากอีกเครื่อง

เปิด `http://IP_PI:8765` บน Pi ก่อน แล้วเปิด URL เดียวกันบนคอม/มือถือที่อยู่ LAN เดียวกัน กด Ctrl+Shift+R บนคอมเพื่อโหลด JS ใหม่ ไม่ใช้ localhost ของคอม ไม่ต้องสร้าง SSH tunnel

ให้ terminal SSH ที่รัน server เปิดอยู่ ถ้าต้องการไม่ผูกกับ SSH สามารถรัน launcher จาก terminal บนจอ Pi ได้ รุ่นนี้ไม่ได้ตั้ง auto-start/systemd

## 4. ตารางตรวจรับ

| ขั้น | วิธี | ผลที่ต้องได้ |
|---|---|---|
| เริ่มระบบ | โหลดโมเดล; สร้าง TEST-LAN-001 | ไม่มี error; ประวัติเริ่มว่างได้เพราะ data ใหม่ |
| สี | วางกระดาษขาว/วัตถุดำ ถ่ายและดาวน์โหลดต้นฉบับ | เทียบภาพสดกับ JPEG ใน viewer นอกเบราว์เซอร์ ขาว/ดำต้องไม่สลับ |
| ภาพสด | เคลื่อนวัตถุหรือจับเวลาจากฉากเดียวกัน | เก็บเวลาหน่วงจริงและสภาพแสง ให้ผู้ใช้ตัดสินว่ายอมรับได้ ไม่อ้างว่าได้ 10 FPS โดยไม่วัด |
| วงรอบ/กล้อง | เข้าออกประวัติ กลับมาเปิดกล้อง 3 ครั้ง กด reconnect | ไม่สะสมความหน่วง กลับมารับภาพได้ ไม่ต้องถอดสาย CSI ขณะมีไฟ |
| ผลตรวจ | ถ่ายภาพยางหลายภาพแล้ววิเคราะห์ | จำนวนภาพตรงกับผล; ข้อผิดพลาดต้องไม่กลายเป็น Normal |
| หมายเหตุ/รอบ | บันทึกข้อความ; ขณะ A วิเคราะห์ เปิดรอบ B | ข้อความยังอยู่ ช่องล็อกตอนส่งข้อมูล; ไม่เด้งไป A เอง |
| ยืนยัน/ส่งออก | ยืนยันแล้วส่ง ZIP | session.json, results.csv และภาพครบ; รอบยืนยันแล้วแก้ไม่ได้ |
| ความคงอยู่ | Ctrl+C แล้วรัน launcher เดิมอีกครั้ง | ประวัติ/ภาพ/ผลเดิมของพื้นที่ทดสอบยังอยู่ |
| environment | เปรียบเทียบ pip freeze ก่อน/หลัง | ไม่มีแพ็กเกจเปลี่ยน ไม่ใช้ environment โมเดลติดตั้งอะไร |

รอบทดสอบสีที่ใช้กระดาษไม่ใช่ข้อมูลประเมินโมเดลยาง ควรสร้างรอบทดสอบยางแยกต่างหาก การทำงานครบ flow ไม่ใช่หลักฐานความแม่นยำหรือการตรวจครบวง

## 5. เก็บหลักฐานและตรวจ environment

เปิด SSH อีกหน้าต่าง แทน TRIAL_ROOT ด้วย path ที่พิมพ์จากขั้น 2:

```bash
TRIAL_ROOT='/แทนด้วย/path/tire-lan-trial-XXXXXX'
UI_PY=$(cat "$TRIAL_ROOT/ui-python.txt")
cd "$TRIAL_ROOT/code"
PYTHONDONTWRITEBYTECODE=1 "$UI_PY" scripts/diagnose-camera.py
# ถ้ามี session ID เต็ม 32 ตัวจาก session.json ให้ใช้ --session เพื่อเก็บภาพต้นฉบับด้วย
# PYTHONDONTWRITEBYTECODE=1 "$UI_PY" scripts/diagnose-camera.py --session SESSION_ID_32_HEX
PYTHONDONTWRITEBYTECODE=1 "$UI_PY" -m pip freeze > "$TRIAL_ROOT/ui-packages.after-test.txt"
cmp "$TRIAL_ROOT/ui-packages.before.txt" "$TRIAL_ROOT/ui-packages.after-test.txt"
cat "$TRIAL_ROOT/commit.txt"
```

diagnose-camera อ่าน localhost ของ Pi ได้แม้เปิด LAN ไม่เปิดกล้องแข่งกับ server รายงานอยู่ outputs/camera-diagnostic-* ภายใต้โค้ดใหม่ เก็บ diagnostics.json, preview, JPEG ต้นฉบับ, commit, preflight และข้อสังเกต เวลา request_ms ไม่ใช่ sensor-to-screen latency; cache_age_ms เริ่มหลังสร้าง JPEG

## 6. ถ้าเปิดไม่ได้

- Connection refused: ตรวจว่า server ยังทำงาน ไม่มี error พอร์ตชน และ URL ใช้ IP/8765 ถูกต้อง
- Pi เปิดเองได้ แต่คอม timeout: ตรวจ LAN เดียวกัน, guest Wi-Fi/client isolation และ firewall TCP 8765 เฉพาะ LAN ไม่ปิด firewall ทั้งระบบและไม่ forward port ผ่าน router
- HTTP 403: IP ใน URL ต้องตรง --lan-ip; ไม่ใช้ชื่อ host อื่น รุ่นนี้ตรวจ Host/Origin และไม่ใช้ reverse proxy; hard reload แล้วลองหน้าเว็บตรง
- กล้อง busy: หยุด server เก่า/rpicam ก่อน กด reconnect ใหม่
- กลับสี: ตรวจ JPEG นอกเบราว์เซอร์ก่อน หากไฟล์ถูกต้องตรวจ forced dark/extension/accessibility/display; ถ้า JPEG กลับสีด้วย เก็บหลักฐานเพื่อตรวจกล้อง ไม่กลับสีชดเชยโดยเดา

## 7. หยุด เปิดซ้ำ ย้อนกลับ

หยุดด้วย Ctrl+C เปิดซ้ำด้วย `bash /path/to/TRIAL_ROOT/run-trial.sh` เพื่อใช้ data ทดสอบเดิม อย่ารันขั้นสร้างพื้นที่ใหม่ทุกครั้งหากต้องการดูประวัติเดิม

ย้อนกลับ: หยุดรุ่นทดสอบ แล้วเปิด UI เดิมจากโฟลเดอร์/คำสั่ง/data path เดิม ตัวแปรในบล็อก Bash ไม่เปลี่ยน terminal ต้นทาง ไม่ลบ worktree/data ทดสอบจนสำรองหลักฐานเรียบร้อย ยังไม่ย้ายข้อมูลจริงเข้าสู่รุ่น LAN โดยอัตโนมัติ

## ผลตรวจก่อนส่ง

15 พ.ย. 2026: Python unittest 21 กรณี + Node UI 5 กรณีผ่าน ตรวจ model hashes ตรง release ไม่เพิ่ม dependencies/เปลี่ยน threshold กล้องใน tests เป็นตัวจำลอง ยังไม่ใช่ผลทดสอบ LAN/Pi/สีจริง
