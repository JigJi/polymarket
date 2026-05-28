"""real_trader.py — wraps py-clob-client for real-money order placement.

Two modes:
  - dry_run=True   local EIP-712 sign only, NEVER POSTs to CLOB. Use to
                   validate order construction (tick size, allowance,
                   signature) end-to-end without touching real funds.
  - dry_run=False  POSTs the signed order to Polymarket CLOB.

For a Thai user with a self-custodied MetaMask wallet on Polygon (NOT a
Polymarket UI account), the right config is:
  - signature_type = 0 (EOA)
  - funder = signer wallet address (same as signer for EOA)
  - chain_id = 137 (Polygon mainnet)
  - collateral = USDC.e (0x2791...4174) — VERIFY post April-2026 pUSD migration

Setup steps live in `docs/real_money_setup.md`. Do NOT run this against live
until paper-trade mission gates have passed.

Library: py-clob-client >=0.34.6 (Polymarket official). Install:
  pip install py-clob-client
"""

import json
import os
from dataclasses import dataclass, asdict
from pathlib import Path


@dataclass
class OrderResult:
    """Uniform result for both dry-run and live modes."""
    dry_run: bool
    success: bool
    order_id: str | None
    status: str | None
    error_msg: str | None
    signed_order_json: str | None     # always present
    raw_response: dict | None         # only for live


def _import_clob():
    """Lazy import so the module loads even without py-clob-client installed.
    Raises a friendly error pointing at the install command if missing."""
    try:
        from py_clob_client.client import ClobClient
        from py_clob_client.clob_types import (
            OrderArgs, MarketOrderArgs, OrderType, ApiCreds,
            BalanceAllowanceParams, AssetType, OpenOrderParams, TradeParams,
        )
        from py_clob_client.order_builder.constants import BUY, SELL
        from py_clob_client.constants import POLYGON
        return {
            "ClobClient": ClobClient,
            "OrderArgs": OrderArgs,
            "MarketOrderArgs": MarketOrderArgs,
            "OrderType": OrderType,
            "ApiCreds": ApiCreds,
            "BalanceAllowanceParams": BalanceAllowanceParams,
            "AssetType": AssetType,
            "OpenOrderParams": OpenOrderParams,
            "TradeParams": TradeParams,
            "BUY": BUY, "SELL": SELL, "POLYGON": POLYGON,
        }
    except ImportError as e:
        raise RuntimeError(
            "py-clob-client not installed. Run:\n"
            "  pip install py-clob-client\n"
            f"underlying error: {e}"
        )


class RealTrader:
    """Real-money order placement wrapper.

    Stateful: holds the ClobClient + API creds. Use one instance per process.
    All order methods accept `dry_run` — default True for safety.
    """

    def __init__(self, pk: str, funder: str | None = None,
                 creds_path: str | Path = "data/clob_creds.json",
                 host: str = "https://clob.polymarket.com"):
        clob = _import_clob()
        self._clob = clob
        funder = funder or self._derive_address(pk)
        self.funder = funder
        self.client = clob["ClobClient"](
            host=host,
            chain_id=clob["POLYGON"],
            key=pk,
            signature_type=0,        # EOA = self-custodied MetaMask
            funder=funder,
        )
        self._creds_path = Path(creds_path)
        self._creds_path.parent.mkdir(parents=True, exist_ok=True)
        self._load_or_create_creds()

    @staticmethod
    def _derive_address(pk: str) -> str:
        """Get checksummed address from a private key."""
        try:
            from eth_account import Account
            return Account.from_key(pk).address
        except ImportError:
            raise RuntimeError("eth_account not installed (comes with py-clob-client).")

    def _load_or_create_creds(self):
        if self._creds_path.exists():
            data = json.loads(self._creds_path.read_text())
            creds = self._clob["ApiCreds"](
                api_key=data["api_key"],
                api_secret=data["api_secret"],
                api_passphrase=data["api_passphrase"],
            )
            self.client.set_api_creds(creds)
            return

        # Derive or create via L1 endpoint (deterministic per-key)
        creds = self.client.create_or_derive_api_creds()
        self._creds_path.write_text(json.dumps({
            "api_key": creds.api_key,
            "api_secret": creds.api_secret,
            "api_passphrase": creds.api_passphrase,
            "funder": self.funder,
        }, indent=2))
        os.chmod(self._creds_path, 0o600)  # restrict
        self.client.set_api_creds(creds)

    # ------------------------------------------------------------------
    # Order placement
    # ------------------------------------------------------------------

    def place_buy(self, token_id: str, price: float, size: float,
                  dry_run: bool = True, order_type: str = "GTC") -> OrderResult:
        """Place a BUY limit order on the given token (YES or NO).

        token_id comes from market.clobTokenIds[0] (YES) or [1] (NO).
        price is in dollars (0.01-0.99). size is in shares (will be cost/price).
        """
        clob = self._clob
        args = clob["OrderArgs"](
            token_id=token_id, price=price, size=size, side=clob["BUY"],
        )
        # Local EIP-712 sign — no network call. Validates tick size + signature.
        signed = self.client.create_order(args)
        signed_json = self._order_to_json(signed)

        if dry_run:
            return OrderResult(
                dry_run=True, success=True, order_id=None,
                status="signed_local", error_msg=None,
                signed_order_json=signed_json, raw_response=None,
            )

        ot = getattr(clob["OrderType"], order_type)   # GTC / FOK / GTD
        try:
            resp = self.client.post_order(signed, ot)
        except Exception as e:
            return OrderResult(
                dry_run=False, success=False, order_id=None,
                status="error", error_msg=str(e),
                signed_order_json=signed_json, raw_response=None,
            )
        return OrderResult(
            dry_run=False,
            success=bool(resp.get("success")),
            order_id=resp.get("orderID"),
            status=resp.get("status"),
            error_msg=resp.get("errorMsg"),
            signed_order_json=signed_json,
            raw_response=resp,
        )

    def cancel(self, order_id: str) -> dict:
        return self.client.cancel(order_id)

    def cancel_all(self) -> dict:
        return self.client.cancel_all()

    def get_order(self, order_id: str) -> dict:
        return self.client.get_order(order_id)

    def get_open_orders(self, market_condition_id: str | None = None) -> list[dict]:
        clob = self._clob
        params = clob["OpenOrderParams"](market=market_condition_id) if market_condition_id else None
        return self.client.get_orders(params)

    # ------------------------------------------------------------------
    # Account state
    # ------------------------------------------------------------------

    def get_usdc_balance(self) -> float:
        """USDC.e balance in dollars (NOT raw 6-decimal int)."""
        clob = self._clob
        r = self.client.get_balance_allowance(
            clob["BalanceAllowanceParams"](asset_type=clob["AssetType"].COLLATERAL)
        )
        try:
            return int(r["balance"]) / 1_000_000
        except (TypeError, KeyError, ValueError):
            return 0.0

    def get_position_size(self, token_id: str) -> float:
        """Token (YES or NO) position size in shares."""
        clob = self._clob
        r = self.client.get_balance_allowance(
            clob["BalanceAllowanceParams"](
                asset_type=clob["AssetType"].CONDITIONAL,
                token_id=token_id,
            )
        )
        try:
            return int(r["balance"]) / 1_000_000
        except (TypeError, KeyError, ValueError):
            return 0.0

    def update_allowance(self):
        """One-time allowance set for CTF Exchange. Costs Polygon gas (~$0.01).
        Must be called once before any real trades on a fresh wallet."""
        clob = self._clob
        return self.client.update_balance_allowance(
            clob["BalanceAllowanceParams"](asset_type=clob["AssetType"].COLLATERAL)
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _order_to_json(signed_order) -> str:
        """Best-effort serialization — different py-clob-client versions
        return different signed-order shapes."""
        try:
            from py_clob_client.utilities import order_to_json
            return order_to_json(signed_order)
        except (ImportError, AttributeError):
            pass
        # Fallback — pydantic-ish object or dict
        try:
            return json.dumps(signed_order.dict() if hasattr(signed_order, "dict")
                              else asdict(signed_order))
        except Exception:
            return json.dumps(str(signed_order))


# ---------------------------------------------------------------------------
# CLI smoke-test (dry-run only — never sends real orders)
# ---------------------------------------------------------------------------

def smoke_test():
    """Sanity-check init + signing flow without sending anything.

    Requires env vars:
      POLYMARKET_PK     hex private key (no 0x ok)
      POLYMARKET_FUNDER (optional) wallet address; defaults to signer
    """
    pk = os.environ.get("POLYMARKET_PK")
    if not pk:
        print("Set POLYMARKET_PK env var (hex private key) and re-run.")
        return
    funder = os.environ.get("POLYMARKET_FUNDER")
    print("Initializing RealTrader ...")
    rt = RealTrader(pk=pk, funder=funder)
    print(f"  funder: {rt.funder}")
    print(f"  USDC.e balance: ${rt.get_usdc_balance():,.4f}")
    print()
    print("Open orders:")
    print(f"  {rt.get_open_orders()}")
    print()
    print("Dry-run order construction (token=DUMMY, $0.50 x 1 share):")
    # Use a dummy token_id — this WILL fail signing in newer clients but
    # will exercise the constructor path. Replace with real token for real test.
    try:
        result = rt.place_buy("0" * 78, price=0.50, size=1.0, dry_run=True)
        print(f"  {result}")
    except Exception as e:
        print(f"  signing failed (expected for dummy token): {e}")


if __name__ == "__main__":
    smoke_test()
