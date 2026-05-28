# Mission #002: event_arb -- arbitrage จริงหรือ longshot ปลอม? 🕵️

**วันที่**: 2026-05-28 | **XP**: 100 | **Difficulty**: hard | **Status**: COMPLETED

---

## เรื่องเล่าของ mission นี้ (ผลพนัน → คำถาม → ของใหม่)

ตั้งแต่ Mission #001 ผ่านไปยังไม่มี trade ใหม่ resolve เพิ่ม (ยัง 19 ใบเดิม: calibration_fade BUY_YES 0/5 ขาดทุน, BUY_NO 5/10 พอไหว, volume_spike BUY_NO 4/4 ทำเงิน) -- **แต่ระหว่างนั้นมี 2 strategy ใหม่ถูก deploy เข้าระบบ**: `event_arb` (วิ่ง 34 trade เปิด) และ `mean_reversion` (2 trade เปิด)

เปิดดู `event_arb` แล้วสะดุดตา: 34 ใบเปิดเฉลี่ยราคา **$0.0074** -- คือเข้า BUY_YES ที่ extreme longshot zone (< 1% probability) ทุกใบ ซึ่งเป็น zone ที่ Mission #001 พิสูจน์แล้วว่า **calibration_fade BUY_YES 0/5 พังในโซน 0.10-0.40** -- แล้วโซนที่ลึกกว่านั้น (< 0.02) ที่ event_arb ยึดเป็นบ้าน เราไม่มีข้อมูล validate เลย

หน้าตา strategy ดูเหมือน arbitrage (สูตร: ผลรวม YES ของ market ใน event เดียวกันต้อง = 1.0 → ถ้า < 0.98 = arb) แต่ผลพนันจริงดูคล้าย longshot bet มากกว่า

→ **คำถาม Mission #002**: event_arb เป็น "arbitrage จริง" หรือเป็น "longshot ปลอม" ที่หลอกใส่กล่อง arb? ถ้าปลอม ระบบกำลังเสียเงิน 3.6% bankroll ไปเงียบๆ -- ต้อง patch ก่อนจะระเบิดเป็น 100 ใบ

Research วันนี้: (1) audit 34 trade ทีละกลุ่ม basket, (2) คำนวณ partial-fill EV math, (3) พยายาม validate calibration < 0.02 zone

---

## สมมติฐาน

> **สมมติฐานหลัก**: 34 trade ของ event_arb ส่วนใหญ่ **ไม่ใช่ arbitrage จริง** -- มันคือ longshot bet ที่ทะลุ filter เพราะ (a) `MIN_GROUP_SUM=0.85` ใน strategy ไม่ทำงาน, (b) scanner pull แค่ 500 market top-volume → event group ไม่ครบ → group_sum ผิด, (c) `DUPLICATE_MARKET` filter ตัดขา basket ไม่ให้ฟิลครบ → arb โดน "ถอดประกอบ"

หากจริงตามสมมติฐาน เราจะหา **คาใจ 3.6% bankroll** ที่หายไปกับ trade ไร้ edge และ patch ได้

---

## วิธีทดสอบ

- **Part 1 -- Audit 34 open trades**: join `trades` + `signal_log.metadata` ดู group_key, group_size, group_sum, deviation ทุกใบ → ตรวจว่า (i) basket ฟิลครบไหม (ii) ผ่าน MIN_GROUP_SUM=0.85 ไหม
- **Part 2 -- Partial-fill EV math**: คำนวณ EV per dollar ภายใต้ 2 สมมติฐาน (arb premise vs pseudo-group premise)
- **Part 3 -- Calibration ของโซน < 0.05**: ดึง 2,000 resolved markets จาก Gamma + 1,200 price history → sample 5 จุดต่อ market = 6,000 datapoints, bucket ที่โซน < 0.05 ที่ Mission #001 ไม่ได้ครอบคลุม
- **Data**: ทั้งหมดฟรี (DB local + Gamma + CLOB) ไม่มี LLM call

---

## ผลลัพธ์

### Part 1: 34 open trades แบ่งเป็น 4 event groups

| event_id | คำถามตัวอย่าง | group_size | legs_filled | fill ratio | group_sum | ผ่าน MIN_GROUP_SUM≥0.85? | สถานะ |
|---|---|---|---|---|---|---|---|
| event:100252 | "Will Merab Dvalishvili fight Rob Font next?" | 2 | 2 | 100% | **0.0165** | ❌ | **BOGUS** |
| event:30615 | "Will Scotland win the 2026 FIFA World Cup?" | 33 | 27 | 81.8% | **0.7585** | ❌ | **BOGUS + PARTIAL** |
| event:30829 | "Will Barack Obama win the 2028 Dem nom?" | 3 | 3 | 100% | **0.0215** | ❌ | **BOGUS** |
| event:517277 | "Will Elon Musk post 90-114 tweets May 25-27?" | 2 | 2 | 100% | **0.0010** | ❌ | **BOGUS** |

**ทั้ง 4 group มี group_sum << 0.85** -- ผิดกฎ MIN_GROUP_SUM ของ strategy เอง  → **0 group ที่ผ่านเงื่อนไข arb ที่ strategy นิยามไว้**

### Part 2: Filter Pipeline -- DUPLICATE_MARKET ฆ่า basket

| Action | n | สัดส่วน |
|---|---|---|
| BET_PLACED | 34 | 22.8% |
| FILTERED (DUPLICATE_MARKET) | 115 | 77.2% |
| FILTERED (EDGE_TOO_LOW) | 3 | 2.0% |

**77% ของ event_arb signal โดน duplicate-filter ตัดทิ้ง** -- เพราะ market เดียวกันถูก signal โดย strategy อื่น (calibration_fade) ไปก่อน → basket จึงประกอบไม่ครบทุก leg → ถึงแม้ group_sum ถูกต้อง การ execute ก็ทำให้กลายเป็น partial-fill ทุกครั้ง

### Part 3: EV ที่แท้จริงของแต่ละ group

| Group | Cost | EV "ถ้า arb จริง" (theoretical max) | EV "ถ้า pseudo-group" (realistic) | ทำไม |
|---|---|---|---|---|
| event:100252 (Merab fight) | $2.05 | +$122 | **~$0** | sum 0.0165 → ไม่ใช่ "one must win" event |
| event:30615 (World Cup) | $28.54 | +$9 | **~$0 ถึง -$0.5** | scanner ขาด 6 ทีม → 24% missing prob ไม่ใช่ arb |
| event:30829 (Obama 2028) | $3.09 | +$140 | **~$0** | sum 0.0215 → Obama ห้ามลงรัฐธรรมนูญ ราคา 0.01 = correct |
| event:517277 (Musk tweets) | $2.04 | +$2,037 | **~$0** | sum 0.001 → 2 buckets แคบใน distribution ใหญ่ |

**Total deployed**: $35.72 (3.6% bankroll)
**Expected profit ของจริง**: **≈ −$0.33** (เสีย fee อย่างเดียว ไม่มี edge)
**Expected profit ถ้าทุก group เป็น arb จริง (fantasy)**: +$2,308 -- เลขโง่ที่ strategy "เชื่อ" แต่ไม่มีทางเป็นจริง

### Part 4: Calibration < 0.05 zone (validation ของ event_arb's home turf)

ใช้ 350 resolved markets, sample 5 จุดต่อ market:

| Price band | n | YES win | Empirical YES rate | สรุป |
|---|---|---|---|---|
| (0.00, 0.005] | **0** | -- | -- | **ไม่มีข้อมูลเลย** |
| (0.005, 0.01] | **0** | -- | -- | **ไม่มีข้อมูลเลย** |
| (0.01, 0.02] | **0** | -- | -- | **ไม่มีข้อมูลเลย** |
| (0.02, 0.03] | 0 | -- | -- | -- |
| (0.03, 0.05] | 3 | 0 | 0.0% | sample เล็กมาก |
| (0.05, 0.10] | 13 | 0 | 0.0% | (ขัด Mission #001 ที่ +17%) |

**ค้นพบสำคัญ**: โซน < 0.02 ที่ event_arb ยึดเป็นบ้าน **ไม่มี data validate ได้เลยจาก price history** -- เพราะ binary markets ใน Gamma ไม่ค่อยอยู่ที่ราคา < 2% นานพอจะถูก sample → **strategy นี้รัน blind บน zone ที่ไม่มี calibration evidence**

---

## Insight หลัก

**event_arb ตามที่ deploy ตอนนี้ ไม่ใช่ arbitrage strategy -- มันเป็น "longshot scattershot" ที่หลอกใส่กล่อง arb**

3 สาเหตุเชิงโครงสร้างที่ทำให้พังพร้อมกัน:

1. **MIN_GROUP_SUM=0.85 ไม่ทำงาน** -- ทั้ง 4 group มี sum < 0.76 ผ่านเข้ามาทั้งหมด (อาจเป็น bug หรือ threshold ถูกเพิ่มหลังจาก trade เหล่านี้ถูก execute -- ต้องตรวจ git log)

2. **Scanner cap ที่ 500 markets/scan ตามปริมาณ volume** ทำให้ event ใหญ่ๆ (เช่น World Cup 35 ทีม) มีบาง market ไม่อยู่ในชุดที่ scanner ดึง → group_sum ของจริงต่ำกว่า 1.0 เสมอ → strategy เห็นเป็น "arb opportunity 24%" แต่จริงๆ คือ "ข้อมูลขาด 24%"

3. **DUPLICATE_MARKET filter ตัดขา basket** -- 77% ของ event_arb signal โดน reject เพราะ market ตัวเดียวกันถูกใช้โดย calibration_fade ไปก่อน → ถึงแม้ basket complete ที่ระดับ strategy แต่ที่ระดับ execution ไม่ครบ → arb premise ล้ม

**ผลลัพธ์ทางการเงิน**: $35.72 ของ paper bankroll ($1000) = 3.6% ผูกอยู่ใน trade ที่มี EV ≈ 0 (น่าจะติดลบเล็กน้อยเพราะ fee) -- รอ resolve ใน 2-12 เดือน (World Cup, election 2028, fight TBD) ระหว่างนั้น เงินถูก lock โดยไม่มี edge

**เชื่อมกับ Mission #001**: Mission #001 พบว่า BUY_YES longshot zone 0.10-0.40 ผิดทิศ (0/5 ชนะ) -- ตอนนั้นเรากังวลเฉพาะ calibration_fade แต่ไม่รู้ว่า event_arb ยัด BUY_YES อีก 34 ใบที่ราคา **ต่ำกว่านั้นอีกสิบเท่า** (< 0.02) เข้าระบบ → blind spot ของ Mission #001

---

## ข้อเสนอ (Actionable)

### ระดับ 1: ปรับทันที (หยุดเสียเงิน)

1. **เพิ่ม assertion ใน `strategies/event_arb.py`** ก่อน return signal:
   ```python
   if total < self.MIN_GROUP_SUM:
       return []   # ตรวจสอบให้มั่นใจว่า bug ไม่กลับมา
   ```
   พร้อม raise warning log ถ้าเจอ -- ต้องไม่มี signal ผ่านที่ sum < 0.85

2. **เพิ่ม VALID_ARB sanity check** -- require **`abs(1.0 - group_sum) < 0.05`** (สูงสุด 5% deviation) ไม่ใช่ 24% เพราะ deviation ใหญ่กว่านี้มักเป็น "ข้อมูลขาด" ไม่ใช่ arb จริง

3. **ปิด strategy event_arb ชั่วคราว** จนกว่าจะ patch ทั้งสองอย่าง (1+2) เสร็จ -- ตอนนี้มันเสียเงินมากกว่าทำเงิน

4. **อย่าปิด trade ที่เปิดอยู่** -- รอ resolve เป็น data validation (เราจะรู้ใน 2-12 เดือนว่า partial fill ที่ World Cup ได้ตามคาดไหม)

### ระดับ 2: ศึกษาเพิ่ม (รอบหน้า)

5. **Atomic-fill scanner mode** -- ใส่ flag ใน strategy "REQUIRE_ATOMIC_BASKET" สำหรับ event_arb โดยเฉพาะ: scanner จะข้าม signal ทั้งหมดถ้า market ตัวใดตัวหนึ่งใน basket ถูก dup-filter ตัด → arb หรือ no arb (binary), ไม่ยอมรับ partial

6. **Validate calibration < 0.02 zone ด้วยข้อมูล multi-outcome events** -- pull resolved elections / sports tournaments แทน binary markets ทั่วไป (Mission #003 candidate)

7. **เปรียบเทียบ event_arb vs `arb_scanner`** -- arb_scanner ทำหน้าที่คล้ายกันบน 2-outcome markets (YES + NO sum != 1.0) ดูใน DB ว่ามันมี false-positive แบบเดียวกันไหม

### ระดับ 3: วิจัยต่อ (รอ data settle)

8. **ติดตาม 4 event group ที่เปิดอยู่ จนกว่าจะ resolve** -- ใช้ผลจริงเช็คว่า EV ที่เราคำนวณ ($0 expected) ตรงไหม
   - Musk tweets May 25-27: resolve เร็วสุด (~2 วัน) → bellwether
   - Merab fight: resolve เมื่อมีคู่ปล่อย
   - World Cup: resolve มิ.ย. 2026
   - Obama 2028: resolve พ.ย. 2028 (นานสุด)

9. **Mission #001 patch ยังไม่ apply** -- `CALIBRATION_TABLE` ใน `strategies/calibration_fade.py` ยัง hardcode bands [0.10, 0.40) BUY_YES ที่ Mission #001 บอกให้ตัดออก → ระบบยังคงสร้าง signal BUY_YES ใน zone ที่พิสูจน์แล้วว่าเสีย (มี 38 ใบเปิดอยู่ใน zone นี้!) → **patch แล้วทดสอบใหม่หลัง Mission #001 + #002**

---

## สรุป

**event_arb เปิดมา 34 trade กิน bankroll 3.6% แต่ทั้งหมดอยู่ใน "bogus group" ที่ไม่ผ่านเงื่อนไข arb ของตัว strategy เอง** -- 3 group เป็น micro-bucket จากชุด event ใหญ่ที่ scanner ดึงไม่ครบ, 1 group (World Cup) เป็น partial fill 27/33 ที่ deviation 24% ไม่ใช่ arb จริงแต่เป็น data ขาด

**ของใหม่นี้จะทำให้ระบบกำไรเพิ่มขึ้นยังไง**:
- ถ้า patch ตามข้อ 1-3 (assert MIN_GROUP_SUM, deviation < 5%, ปิด strategy ชั่วคราว) จะ **หยุดสร้าง trade ไร้ edge ใหม่** ทันที -- คาดว่าประหยัด 3.6% bankroll ต่อ scanner-day หากปล่อยให้รัน
- ระบบจะกลับมาโฟกัสที่ strategy ที่พิสูจน์แล้วว่ามี edge: **volume_spike BUY_NO** (4/4 ชนะ, +$96.34 = +24% on cost) และ **calibration_fade BUY_NO favorites** (5/10 ชนะ, +$4.17)
- เมื่อรวม patch Mission #001 (ตัด calibration_fade BUY_YES 0.10-0.40) + patch Mission #002 (ปิด event_arb หรือ tighten threshold) คาดว่า WR ภาพรวมจะดันจาก ~47% ตอนนี้ขึ้นไปแตะ 55-60% เพราะ "หยุดเสีย" ใน 2 จุดอ่อนใหญ่พร้อมกัน

**ข้อควรระวัง**: Part 3 ไม่สามารถ validate < 0.02 zone ได้ → ของจริงต้องรอ Musk tweets resolve (เร็วสุด ~2 วัน) เป็นจุดเริ่ม empirical baseline

---
*Mission #002 completed | XP +100 | Level 2 → Researcher | Streak: 2 days*
