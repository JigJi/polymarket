# Real-Money Setup Runbook

ขั้นตอนเริ่มเล่นเงินจริงบน Polymarket จากไทย ใช้ wallet ของตัวเอง + CLOB API ตรง (ไม่ใช่ Polymarket UI ที่ block ไทย)

**ทำตามลำดับ. อย่าข้าม. ห้ามแตะ live mode จนกว่า paper จะผ่าน 100 settled trades (ตอนนี้ ~91).**

---

## ขั้น 0 — Pre-flight checks

- [ ] Paper trade ผ่าน 100+ settled trades (ดู `python main.py --stats`)
- [ ] Paper WR > 50% หรือ settled P&L > 0
- [ ] ผ่าน `python mission_gate.py` แล้ว ALLOW% > 5% (ถ้า 0% = gate strict เกิน → revisit thresholds)
- [ ] อ่าน `reference-thai-access.md` ใน memory แล้วเข้าใจ legal/tax exposure

---

## ขั้น 1 — สร้าง wallet (15 นาที)

1. **ติดตั้ง MetaMask** (browser extension หรือ mobile app) — https://metamask.io
2. **สร้าง wallet ใหม่** — `Create New Wallet`
   - **เขียน seed phrase 12 คำใส่กระดาษ** เก็บ off-line — ห้าม screenshot, ห้าม cloud
   - ใส่ password ที่จำได้แต่ unique (ไม่ใช้ของ project อื่น)
3. **เพิ่ม Polygon mainnet เข้า MetaMask:**
   - Settings → Networks → Add Network → Add Manually
   - Network Name: `Polygon Mainnet`
   - RPC URL: `https://polygon-rpc.com`
   - Chain ID: `137`
   - Currency Symbol: `POL`
   - Block Explorer: `https://polygonscan.com`
4. **Switch network เป็น Polygon** (top dropdown ของ MetaMask)
5. **บันทึก:**
   - Wallet address (0x...): _____________
   - Save seed phrase ที่ปลอดภัย — **ห้ามใส่ในเครื่อง dev**

⚠️ **ห้ามให้ Claude หรือใครเห็น seed phrase / private key** — ใส่ใน env var เท่านั้น

---

## ขั้น 2 — โอน USDC จาก Bitkub (30 นาที-2 ชม.)

1. **Login Bitkub** — bitkub.com
2. **ซื้อ USDC** ด้วย THB (PromptPay free) — เริ่ม **$20 พอ** สำหรับ initial test (ห้ามใส่เยอะ)
3. **Withdraw → USDC → Polygon network**
   - **เลือก network = "Polygon (POL)"** (ไม่ใช่ Ethereum, ไม่ใช่ BSC — ถ้าเลือกผิดจะ lost)
   - Address = MetaMask wallet address ของขั้น 1
   - Fee ~1 USDC + Polygon gas
4. **รอ 5-10 นาที** ดูใน MetaMask → asset list → ควรเห็น USDC.e
   - ถ้าไม่ขึ้น: Click "Import token" → contract `0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174` (USDC.e on Polygon)

**ระวัง:** Polymarket ใช้ **USDC.e** (bridged) ไม่ใช่ **USDC native** ที่ Circle เพิ่งออก — เช็คตอน April 2026 มี migration เป็น **pUSD** อาจ change ดู `docs.polymarket.com/concepts/pusd`

5. **เพิ่ม POL gas นิดหน่อย** — เก็บ ~$1 worth ของ POL (matic) ไว้จ่ายค่า gas. ส่วนใหญ่ bridge นี้ Bitkub โอน POL ฟรีตอน withdraw แต่อาจ 0 — ถ้า 0, ส่ง $1 worth ผ่าน Binance หรือ swap บน QuickSwap

---

## ขั้น 3 — เลือก VPS offshore (15 นาที)

ห้าม IP ของ Thailand เพราะ CLOB API reject orders จาก geo-blocked countries

**แนะนำ provider:**

| Provider | Cheapest plan | Regions ที่แนะนำ |
|---|---|---|
| **Linode/Akamai** | $5/mo (1 GB RAM) | Tokyo, Singapore |
| **Vultr** | $5/mo | Tokyo, Singapore, Sydney |
| **Hetzner** | €4.51/mo | Helsinki, Falkenstein |
| **OVH** | $3.50/mo | Singapore, Toronto |
| **Contabo** | $5/mo | Singapore |

**ไม่แนะนำ:** AWS / GCP / Azure — IP range mark เป็น "datacenter" บางทีโดน block + แพง

ตั้งค่า:
1. Sign up จ่ายด้วย credit card (ห้ามใช้ Thai address)
2. Spin up Ubuntu 22.04 LTS, $5/mo plan, **region Tokyo หรือ Singapore**
3. SSH ผ่าน key (ไม่ใช้ password)
4. **ทดสอบ IP ก่อนเริ่ม:** `curl https://ipinfo.io` ต้องไม่ขึ้น "TH"

---

## ขั้น 4 — Install + Test บน VPS (30 นาที)

```bash
# On VPS
ssh root@<vps-ip>
apt update && apt install -y python3.10 python3.10-venv git
git clone <your repo here>  # หรือ scp project ไป
cd polymarket
python3.10 -m venv venv && source venv/bin/activate
pip install -r requirements.txt

# Verify CLOB API reachable from this IP
curl https://clob.polymarket.com/health
# Should return: {"status":"ok"}
```

ถ้า return error 451/403 = IP block — เปลี่ยน VPS region

---

## ขั้น 5 — สร้าง API creds (5 นาที)

**On VPS** (ไม่ใช่เครื่อง dev):

```bash
export POLYMARKET_PK="0xYOUR_PRIVATE_KEY_HERE"     # MetaMask -> Account Details -> Export Private Key
export POLYMARKET_FUNDER="0xYOUR_WALLET_ADDRESS"

python real_trader.py    # smoke test — สร้าง creds + check balance
```

ครั้งแรกจะ:
1. Connect to CLOB
2. Generate API credentials (deterministic จาก private key)
3. Save ที่ `data/clob_creds.json` (chmod 600)
4. Print balance + dry-run order construction

ถ้า error `INVALID_API_KEY` → check `signature_type=0` ใน real_trader.py (ผมตั้งให้แล้ว)

---

## ขั้น 6 — ตั้ง CTF allowance (one-time, ~$0.01 gas)

ก่อนเทรดได้ ต้อง approve CTF Exchange contract ให้ใช้ USDC.e ของเรา:

```python
# python -c "..."
from real_trader import RealTrader
import os
rt = RealTrader(pk=os.environ['POLYMARKET_PK'], funder=os.environ['POLYMARKET_FUNDER'])
print(rt.update_allowance())   # one-time onchain tx
```

รอ 1-2 นาที check บน polygonscan: tx confirmed

---

## ขั้น 7 — Dry-run บน real ticker (10 นาที)

หา token_id จริง:
```bash
curl 'https://gamma-api.polymarket.com/markets?limit=1&active=true&closed=false' | python -c "
import json, sys
m = json.loads(sys.stdin.read())[0]
print('market:', m['question'])
print('YES token:', json.loads(m['clobTokenIds'])[0])
"
```

Test:
```python
from real_trader import RealTrader
import os
rt = RealTrader(pk=os.environ['POLYMARKET_PK'], funder=os.environ['POLYMARKET_FUNDER'])
result = rt.place_buy(
    token_id="<from above>",
    price=0.50,
    size=2.0,           # 2 shares × $0.50 = $1 cost
    dry_run=True,       # local sign only, NOT submitted
)
print(result)
# Expect: dry_run=True, success=True, signed_order_json=<JSON>
```

ถ้า signed_order_json ออกมา = constructor + signing path OK

---

## ขั้น 8 — Switch to live (ทำเมื่อพร้อมจริง)

⚠️ **ก่อน flip dry_run=False ตรวจ checklist:**
- [ ] Paper ผ่าน 100+ trades + WR > 50%
- [ ] mission_gate ALLOW% > 5% on recent paper trades
- [ ] เริ่มด้วย **$1-5 per trade** เท่านั้น (สบายใจค่อยขึ้น)
- [ ] เปิด `data/clob_creds.json` ตรวจ chmod 600 — ห้าม push git
- [ ] Add `data/clob_creds.json` to `.gitignore`
- [ ] Backup seed phrase ก่อนทุกอย่าง

```python
rt.place_buy(token_id="...", price=0.50, size=2.0, dry_run=False)  # LIVE
```

ทำ 5-10 trades manual ก่อนเชื่อมเข้า scanner — ตรวจว่า order status เปลี่ยนถูกต้อง, balance ลด, position แสดง

---

## ขั้น 9 — Connect scanner (ทำหลัง manual confirm)

แก้ scanner.py: เพิ่ม flag `--real` ที่เปลี่ยน `state_db.insert_trade()` → `real_trader.place_buy()` + `state_db.insert_trade(...)` log ของ real trade ที่เกิดจริง

(โค้ดส่วนนี้ทำได้หลังจากขั้น 7-8 ผ่าน — มีหลาย edge case ที่ต้องเจอจริงก่อนเขียน defensive)

---

## ห้าม:
- ❌ commit `data/clob_creds.json` (ใส่ใน `.gitignore`)
- ❌ commit `.env` ที่มี `POLYMARKET_PK`
- ❌ share private key กับใคร (รวมถึง Claude)
- ❌ Live mode ก่อน paper proof 100 trades
- ❌ Position size > 2% ของ bankroll per trade
- ❌ Run `cancel_all()` ตอน live ถ้าไม่ได้ตั้งใจ

## เมื่อมีปัญหา:
- Error `NOT_ENOUGH_ALLOWANCE` → run `rt.update_allowance()` (ขั้น 6)
- Error `INVALID_ORDER_MIN_SIZE` → size ต่ำกว่า $1 (ส่วนใหญ่ของ market)
- Error `INVALID_ORDER_MIN_TICK_SIZE` → price ต้อง 0.01/0.001/0.0001 step ตาม market
- Order stuck `live` → ราคา ไม่ทำให้ match — แก้ price ใหม่ + cancel เก่า

---

**Last updated:** 2026-05-28 — verify `docs.polymarket.com/concepts/pusd` ถ้าทำหลัง pUSD migration
