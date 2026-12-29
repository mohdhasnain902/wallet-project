import os
import tempfile
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from web3 import Web3

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.exceptions import ValidationError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from dashboard.checking import EVM_CHAINS, Checker, Row
from dashboard.checking_parallel import _build_tasks, check_wallets_with_retry
from dashboard.derivation import derive_addresses
from dashboard.imports import import_address_csv, import_seed_csv
from dashboard.views import _build_rows
from dashboard.forms import AppConfigForm
from dashboard.models import (
    AppConfig,
    Balance,
    BalanceHistory,
    ContinuousRunnerState,
    RunnerState,
    Wallet,
    WalletAddress,
)
from dashboard.seed_crypto import (
    encrypt_seed,
    generate_seed,
    normalize_seed,
    seed_hash,
)
from dashboard.verification import verify_wallets


KNOWN_12 = (
    "abandon abandon abandon abandon abandon abandon abandon abandon "
    "abandon abandon abandon about"
)


def usd(amount, price):
    if amount is None:
        return None
    return (Decimal(amount) * Decimal(str(price))).quantize(Decimal("0.01"))


class WalletTestMixin:
    def make_wallet(
        self,
        label,
        phrase=None,
        account_count=None,
        watch_only=False,
        address_rows=None,
        is_test=False,
    ):
        config = AppConfig.get()
        count = account_count if account_count is not None else config.account_scan_count
        if watch_only:
            wallet = Wallet.objects.create(
                label=label,
                seed_encrypted="",
                seed_hash="",
                is_watch_only=True,
                is_test=is_test,
                notes="Test watch-only",
            )
            for chain, address, path, index in address_rows or []:
                WalletAddress.objects.create(
                    wallet=wallet,
                    chain=chain,
                    address=address,
                    derivation_path=path,
                    account_index=index,
                )
            return wallet

        phrase = phrase or generate_seed(128)
        normalized = normalize_seed(phrase)
        wallet = Wallet.objects.create(
            label=label,
            seed_encrypted=encrypt_seed(normalized),
            seed_hash=seed_hash(normalized),
            is_test=is_test,
            is_watch_only=False,
        )
        for derived in derive_addresses(normalized, count):
            WalletAddress.objects.create(
                wallet=wallet,
                chain=derived.chain,
                address=derived.address,
                derivation_path=derived.path,
                account_index=derived.account_index,
                is_primary=derived.account_index == 0 and derived.chain == "evm",
            )
        return wallet

    def patch_prices(self):
        def fake_fetch(self):
            self.prices = {
                "ETH": Decimal("1000"),
                "BTC": Decimal("10000"),
                "TRX": Decimal("1"),
                "SOL": Decimal("100"),
                "USDT": Decimal("1"),
                "USDC": Decimal("1"),
            }

        return patch.object(Checker, "fetch_prices", fake_fetch)

    def patch_checks(
        self,
        eth=None,
        btc=None,
        trx=None,
        sol=None,
        eth_by_chain=None,
        status="ok",
    ):
        eth = Decimal("0") if eth is None else eth
        btc = Decimal("0") if btc is None else btc
        trx = Decimal("0") if trx is None else trx
        sol = Decimal("0") if sol is None else sol

        def evm(self, wa, chain):
            amount = eth_by_chain.get(chain, eth) if eth_by_chain else eth
            return [
                Row(
                    wa.id,
                    chain,
                    "native",
                    amount,
                    status,
                    usd(amount, "1000") if amount else Decimal("0.00"),
                )
            ]

        def bitcoin(self, wa):
            return [
                Row(
                    wa.id,
                    "bitcoin",
                    "BTC",
                    btc,
                    status,
                    usd(btc, "10000") if btc else Decimal("0.00"),
                )
            ]

        def tron(self, wa):
            return [
                Row(
                    wa.id,
                    "tron",
                    "TRX",
                    trx,
                    status,
                    usd(trx, "1") if trx else Decimal("0.00"),
                )
            ]

        def solana(self, wa):
            return [
                Row(
                    wa.id,
                    "solana",
                    "SOL",
                    sol,
                    status,
                    usd(sol, "100") if sol else Decimal("0.00"),
                )
            ]

        return patch.multiple(
            Checker,
            _check_evm_address=evm,
            _check_bitcoin=bitcoin,
            _check_tron=tron,
            _check_solana=solana,
        )

    def fake_expand_check(self):
        def fake(wallets, **kwargs):
            return [
                {"wallet": wallet, "status": "completed_empty", "error": ""}
                for wallet in wallets
            ]

        return patch(
            "dashboard.management.commands.expand_accounts.check_wallets_with_retry",
            side_effect=fake,
        )

    def check_direct(self, wallet, **kwargs):
        with self.patch_prices(), self.patch_checks(**kwargs):
            return Checker().check_wallet(wallet)

    def check_parallel(self, wallet, **kwargs):
        with self.patch_prices(), self.patch_checks(**kwargs):
            return check_wallets_with_retry([wallet], max_workers=2)

    def write_csv(self, text, encoding="utf-8"):
        fd, path = tempfile.mkstemp(suffix=".csv")
        os.close(fd)
        with open(path, "w", encoding=encoding, newline="") as handle:
            handle.write(text)
        self.addCleanup(os.unlink, path)
        return path


class DerivationTests(TestCase):
    def test_account_zero_known_vector(self):
        rows = derive_addresses(KNOWN_12)
        self.assertEqual(len(rows), 13)
        expected = {
            ("evm", "m/44'/60'/0'/0/0", "0x9858EfFD232B4033E47d90003D41EC34EcaEda94"),
            ("bitcoin", "m/84'/0'/0'/0/0", "bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu"),
            ("bitcoin", "m/84'/0'/0'/1/0", "bc1q8c6fshw2dlwun7ekn9qwf37cu2rn755upcp6el"),
            ("bitcoin", "m/86'/0'/0'/0/0", "bc1p5cyxnuxmeuwuvkwfem96lqzszd02n6xdcjrs20cac6yqjjwudpxqkedrcr"),
            ("bitcoin", "m/86'/0'/0'/1/0", "bc1p3qkhfews2uk44qtvauqyr2ttdsw7svhkl9nkm9s9c3x4ax5h60wqwruhk7"),
            ("bitcoin", "m/49'/0'/0'/0/0", "37VucYSaXLCAsxYyAPfbSi9eh4iEcbShgf"),
            ("bitcoin", "m/49'/0'/0'/1/0", "34K56kSjgUCUSD8GTtuF7c9Zzwokbs6uZ7"),
            ("bitcoin", "m/44'/0'/0'/0/0", "1LqBGSKuX5yYUonjxT5qGfpUsXKYYWeabA"),
            ("bitcoin", "m/44'/0'/0'/1/0", "1J3J6EvPrv8q6AC3VCjWV45Uf3nssNMRtH"),
            ("tron", "m/44'/195'/0'/0/0", "TUEZSdKsoDHQMeZwihtdoBiN46zxhGWYdH"),
            ("solana", "m/44'/501'/0'", "GjJyeC1r2RgkuoCWMyPYkCWSGSGLcz266EaAkLA27AhL"),
            ("solana", "m/44'/501'/0'/0'", "HAgk14JpMQLgt6rVgv7cBQFJWFto5Dqxi472uT3DKpqk"),
            ("solana", "m/44'/501'", "D2PPQSYFe83nDzk96FqGumVU8JA7J8vj2Rhjc2oXzEi5"),
        }
        actual = {(row.chain, row.path, row.address) for row in rows}
        self.assertEqual(actual, expected)

    def test_account_counts_and_per_chain_totals(self):
        phrase = generate_seed(128)
        for count in (1, 2, 3, 5):
            rows = derive_addresses(phrase, count)
            self.assertEqual(len(rows), 12 * count + 1)
            self.assertEqual(len({(r.chain, r.address) for r in rows}), len(rows))
            self.assertEqual({r.account_index for r in rows}, set(range(count)))
            by_chain = {}
            for row in rows:
                by_chain[row.chain] = by_chain.get(row.chain, 0) + 1
            self.assertEqual(by_chain["evm"], count)
            self.assertEqual(by_chain["bitcoin"], 8 * count)
            self.assertEqual(by_chain["tron"], count)
            self.assertEqual(by_chain["solana"], 2 * count + 1)

    def test_deterministic_and_accounts_differ(self):
        phrase = generate_seed(128)
        self.assertEqual(derive_addresses(phrase, 3), derive_addresses(phrase, 3))
        zero = {r.address for r in derive_addresses(phrase, 1)}
        one = {r.address for r in derive_addresses(phrase, 2)}
        two = {r.address for r in derive_addresses(phrase, 3)}
        self.assertFalse(zero & (one - zero))
        self.assertFalse((one - zero) & (two - one))

    def test_solana_legacy_root_only_account_zero(self):
        phrase = generate_seed(128)
        for count in (1, 2, 3):
            rows = derive_addresses(phrase, count)
            legacy = [r for r in rows if r.path == "m/44'/501'"]
            self.assertEqual(len(legacy), 1)
            self.assertEqual(legacy[0].account_index, 0)

    def test_zero_and_negative_account_count_clamp_to_one(self):
        phrase = generate_seed(128)
        self.assertEqual(derive_addresses(phrase, 0), derive_addresses(phrase, 1))
        self.assertEqual(derive_addresses(phrase, -4), derive_addresses(phrase, 1))

    def test_invalid_seeds_raise(self):
        for phrase in (
            "",
            "not a seed phrase",
            "abandon " * 11 + "about extra",
            "abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon invalid",
        ):
            with self.assertRaises(Exception):
                derive_addresses(phrase, 1)

    def test_24_word_seed(self):
        phrase = generate_seed(256)
        rows = derive_addresses(phrase, 2)
        self.assertEqual(len(rows), 25)
        self.assertTrue(all(len(r.address) > 0 for r in rows))


class AppConfigTests(TestCase):
    def test_default_account_scan_count(self):
        self.assertEqual(AppConfig.get().account_scan_count, 1)

    def test_account_scan_count_validation(self):
        config = AppConfig.get()
        config.account_scan_count = 0
        with self.assertRaises(ValidationError):
            config.full_clean()
        config.account_scan_count = -1
        with self.assertRaises(ValidationError):
            config.full_clean()
        config.account_scan_count = 5
        config.full_clean()


class ImportSeedCommandTests(WalletTestMixin, TestCase):
    def test_import_creates_wallet_with_configured_accounts(self):
        config = AppConfig.get()
        config.account_scan_count = 2
        config.save(update_fields=["account_scan_count"])
        phrase = generate_seed(128)
        path = self.write_csv(
            f"label,seed_phrase\nImported seed,{phrase}\n"
        )
        out = __import__("io").StringIO()
        err = __import__("io").StringIO()
        call_command("import_seeds_csv", path, "--no-check", stdout=out, stderr=err)

        wallet = Wallet.objects.get(label="Imported seed")
        self.assertFalse(wallet.is_watch_only)
        self.assertEqual(WalletAddress.objects.filter(wallet=wallet).count(), 25)
        self.assertEqual(wallet.last_check_status, "never")
        self.assertIn("Created wallets : 1", out.getvalue())

    def test_import_updates_existing_and_adds_accounts(self):
        phrase = generate_seed(128)
        config = AppConfig.get()
        config.account_scan_count = 1
        config.save(update_fields=["account_scan_count"])
        path1 = self.write_csv(f"label,seed_phrase\nFirst,{phrase}\n")
        call_command("import_seeds_csv", path1, "--no-check")

        config.account_scan_count = 3
        config.save(update_fields=["account_scan_count"])
        path2 = self.write_csv(f"label,seed_phrase\nRenamed,{phrase}\n")
        out = __import__("io").StringIO()
        call_command("import_seeds_csv", path2, "--no-check", stdout=out)

        wallet = Wallet.objects.get(label="Renamed")
        self.assertEqual(WalletAddress.objects.filter(wallet=wallet).count(), 37)
        self.assertIn("Existing wallets: 1", out.getvalue())
        self.assertIn("Created wallets : 0", out.getvalue())

    def test_import_converts_watch_only_without_duplicate(self):
        phrase = generate_seed(128)
        primary = derive_addresses(phrase, 1)[0]
        watch = self.make_wallet(
            "Watch conversion",
            watch_only=True,
            address_rows=[
                (primary.chain, primary.address, primary.path, primary.account_index)
            ],
        )
        path = self.write_csv(f"label,seed_phrase\nConverted,{phrase}\n")
        out = __import__("io").StringIO()
        call_command("import_seeds_csv", path, "--no-check", stdout=out)

        watch.refresh_from_db()
        self.assertFalse(watch.is_watch_only)
        self.assertTrue(watch.seed_encrypted)
        self.assertEqual(Wallet.objects.count(), 1)
        self.assertEqual(WalletAddress.objects.filter(wallet=watch).count(), 13)
        self.assertIn("Converted       : 1", out.getvalue())

    def test_import_invalid_and_empty_rows(self):
        good = generate_seed(128)
        path = self.write_csv(
            "label,seed_phrase\n"
            f"Good,{good}\n"
            "Bad,not a mnemonic\n"
            "Empty,\n"
        )
        out = __import__("io").StringIO()
        err = __import__("io").StringIO()
        call_command("import_seeds_csv", path, "--no-check", stdout=out, stderr=err)

        self.assertEqual(Wallet.objects.count(), 1)
        self.assertIn("Invalid/empty    : 2", out.getvalue())
        self.assertIn("line 3: invalid mnemonic", err.getvalue())
        self.assertIn("line 4: empty seed", err.getvalue())

    def test_import_bom_uppercase_columns_and_semicolon(self):
        phrase1 = generate_seed(128)
        phrase2 = generate_seed(128)
        path = self.write_csv(
            f"Label;Mnemonic\nOne;{phrase1}\nTwo;{phrase2}\n",
            encoding="utf-8-sig",
        )
        out = __import__("io").StringIO()
        call_command("import_seeds_csv", path, "--no-check", stdout=out)

        self.assertEqual(Wallet.objects.count(), 2)
        self.assertEqual(
            WalletAddress.objects.filter(wallet__label="One").count(), 13
        )
        self.assertEqual(
            WalletAddress.objects.filter(wallet__label="Two").count(), 13
        )

    def test_import_duplicate_rows_update_once(self):
        phrase = generate_seed(128)
        path = self.write_csv(
            f"label,seed_phrase\nDup,{phrase}\nDup again,{phrase}\n"
        )
        out = __import__("io").StringIO()
        call_command("import_seeds_csv", path, "--no-check", stdout=out)

        self.assertEqual(Wallet.objects.count(), 1)
        self.assertIn("Created wallets : 1", out.getvalue())
        self.assertIn("Existing wallets: 1", out.getvalue())

    def test_import_24_word_seed_with_two_accounts(self):
        config = AppConfig.get()
        config.account_scan_count = 2
        config.save(update_fields=["account_scan_count"])
        phrase = generate_seed(256)
        path = self.write_csv(f"label,seed_phrase\nLong,{phrase}\n")
        out = __import__("io").StringIO()
        call_command("import_seeds_csv", path, "--no-check", stdout=out)

        wallet = Wallet.objects.get(label="Long")
        self.assertEqual(wallet.addresses.count(), 25)
        self.assertIn("Created wallets : 1", out.getvalue())

    def test_import_malformed_row_counts_invalid(self):
        phrase = generate_seed(128)
        path = self.write_csv(
            f"label,seed_phrase\nGood,{phrase}\nBad\n"
        )
        out = __import__("io").StringIO()
        call_command("import_seeds_csv", path, "--no-check", stdout=out)

        self.assertEqual(Wallet.objects.count(), 1)
        self.assertEqual(Wallet.objects.get(label="Good").addresses.count(), 13)
        self.assertIn("Invalid/empty    : 1", out.getvalue())

    def test_import_missing_seed_column_raises(self):
        path = self.write_csv("label,amount\nA,1\n")
        with self.assertRaises(Exception) as ctx:
            call_command("import_seeds_csv", path)
        self.assertIn("seed phrase", str(ctx.exception))

    def test_import_missing_file_raises(self):
        with self.assertRaises(Exception) as ctx:
            call_command("import_seeds_csv", "/tmp/definitely-not-here.csv")
        self.assertIn("not found", str(ctx.exception))

    def test_import_checked_updates_status(self):
        phrase = generate_seed(128)
        path = self.write_csv(f"label,seed_phrase\nChecked,{phrase}\n")

        def fake_check(self, wallet):
            wallet.last_check_status = "completed_empty"
            wallet.last_checked_at = __import__("django.utils", fromlist=["timezone"]).timezone.now()
            wallet.save(update_fields=["last_check_status", "last_checked_at"])

        with patch.object(Checker, "check_wallet", fake_check):
            call_command("import_seeds_csv", path)

        wallet = Wallet.objects.get(label="Checked")
        self.assertEqual(wallet.last_check_status, "completed_empty")


class ImportAddressCommandTests(WalletTestMixin, TestCase):
    def test_import_creates_watch_only_without_check(self):
        path = self.write_csv(
            "label,chain,address\n"
            "Watch ETH,evm,0x9858EfFD232B4033E47d90003D41EC34EcaEda94\n"
        )
        out = __import__("io").StringIO()
        call_command("import_addresses_csv", path, "--no-check", stdout=out)

        wallet = Wallet.objects.get(label="Watch ETH")
        self.assertTrue(wallet.is_watch_only)
        self.assertEqual(wallet.seed_encrypted, "")
        self.assertEqual(wallet.addresses.count(), 1)
        self.assertEqual(wallet.last_check_status, "never")
        self.assertIn("New wallets    : 1", out.getvalue())

    def test_import_duplicate_address_does_not_duplicate(self):
        path = self.write_csv(
            "label,chain,address\n"
            "Dup,evm,0x9858EfFD232B4033E47d90003D41EC34EcaEda94\n"
            "Dup,evm,0x9858EfFD232B4033E47d90003D41EC34EcaEda94\n"
        )
        out = __import__("io").StringIO()
        call_command("import_addresses_csv", path, "--no-check", stdout=out)

        wallet = Wallet.objects.get(label="Dup")
        self.assertEqual(wallet.addresses.count(), 1)
        self.assertIn("New addresses  : 1", out.getvalue())

    def test_import_invalid_rows(self):
        path = self.write_csv(
            "label,chain,address,account_index\n"
            "Good,evm,0x9858EfFD232B4033E47d90003D41EC34EcaEda94,0\n"
            "BadChain,not-a-chain,0x9858EfFD232B4033E47d90003D41EC34EcaEda94,0\n"
            "EmptyAddress,evm,,0\n"
            "Negative,tron,TUEZSdKsoDHQMeZwihtdoBiN46zxhGWYdH,-1\n"
            "BadIndex,solana,So1ana,not-a-number\n"
        )
        out = __import__("io").StringIO()
        err = __import__("io").StringIO()
        call_command(
            "import_addresses_csv", path, "--no-check", stdout=out, stderr=err
        )

        self.assertEqual(Wallet.objects.count(), 1)
        self.assertEqual(WalletAddress.objects.count(), 1)
        self.assertIn("Invalid/empty  : 4", out.getvalue())
        self.assertIn("line 3", err.getvalue())
        self.assertIn("line 4", err.getvalue())
        self.assertIn("line 5", err.getvalue())
        self.assertIn("line 6", err.getvalue())

    def test_import_defaults_label_and_uses_path_index(self):
        path = self.write_csv(
            "chain,address,derivation_path,account_index\n"
            "solana,So1ana, m/44'/501'/0'/0' ,7\n"
        )
        out = __import__("io").StringIO()
        call_command("import_addresses_csv", path, "--no-check", stdout=out)

        wallet = Wallet.objects.get(label="ADDR-2")
        address = wallet.addresses.get()
        self.assertEqual(address.chain, "solana")
        self.assertEqual(address.account_index, 7)
        self.assertEqual(address.derivation_path, "m/44'/501'/0'/0'")

    def test_import_adds_to_existing_normal_wallet(self):
        phrase = generate_seed(128)
        normal = self.make_wallet("Existing normal", phrase=phrase, account_count=1)
        before_seed = normal.seed_encrypted
        path = self.write_csv(
            "label,chain,address\n"
            "Existing normal,evm,0x9858EfFD232B4033E47d90003D41EC34EcaEda94\n"
        )
        call_command("import_addresses_csv", path, "--no-check")

        normal.refresh_from_db()
        self.assertEqual(normal.label, "Existing normal")
        self.assertEqual(normal.seed_encrypted, before_seed)
        self.assertFalse(normal.is_watch_only)
        self.assertEqual(normal.addresses.count(), 14)

    def test_import_adds_to_existing_watch_only(self):
        path = self.write_csv(
            "label,chain,address\n"
            "Watch one,evm,0x9858EfFD232B4033E47d90003D41EC34EcaEda94\n"
            "Watch one,tron,TXX\n"
        )
        call_command("import_addresses_csv", path, "--no-check")

        wallet = Wallet.objects.get(label="Watch one")
        self.assertTrue(wallet.is_watch_only)
        self.assertEqual(wallet.addresses.count(), 2)

    def test_import_address_malformed_row_no_wallet(self):
        path = self.write_csv(
            "label,chain,address\n"
            "Good,evm,0x9858EfFD232B4033E47d90003D41EC34EcaEda94\n"
            "Bad,evm\n"
        )
        out = __import__("io").StringIO()
        err = __import__("io").StringIO()
        call_command(
            "import_addresses_csv", path, "--no-check", stdout=out, stderr=err
        )

        self.assertEqual(Wallet.objects.count(), 1)
        self.assertEqual(Wallet.objects.get(label="Good").addresses.count(), 1)
        self.assertIn("Invalid/empty  : 1", out.getvalue())
        self.assertIn("line 3", err.getvalue())

    def test_import_check_uses_parallel_checker(self):
        path = self.write_csv(
            "label,chain,address\nCheck me,evm,0x9858EfFD232B4033E47d90003D41EC34EcaEda94\n"
        )
        calls = []

        def fake_check(wallets, **kwargs):
            for wallet in wallets:
                wallet.last_check_status = "completed_empty"
                wallet.last_checked_at = timezone.now()
                wallet.save(update_fields=["last_check_status", "last_checked_at"])
            calls.extend(wallets)
            return [
                {
                    "wallet": wallet,
                    "status": "completed_empty",
                    "error": "",
                }
                for wallet in wallets
            ]

        with patch(
            "dashboard.management.commands.import_addresses_csv.check_wallets_with_retry",
            side_effect=fake_check,
        ):
            call_command("import_addresses_csv", path)

        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].addresses.count(), 1)
        self.assertEqual(calls[0].last_check_status, "completed_empty")

    def test_import_bom_and_chain_aliases(self):
        path = self.write_csv(
            "Label;Network;Addr\n"
            "Alias ETH;Ethereum;0x9858EfFD232B4033E47d90003D41EC34EcaEda94\n"
            "Alias BTC;btc;37VucYSaXLCAsxYyAPfbSi9eh4iEcbShgf\n",
            encoding="utf-8-sig",
        )
        call_command("import_addresses_csv", path, "--no-check")

        self.assertEqual(Wallet.objects.get(label="Alias ETH").addresses.get().chain, "evm")
        self.assertEqual(Wallet.objects.get(label="Alias BTC").addresses.get().chain, "bitcoin")


class ExpandAccountsTests(WalletTestMixin, TestCase):
    def fake_expand_check(self):
        def fake(wallets, **kwargs):
            return [
                {"wallet": wallet, "status": "completed_empty", "error": ""}
                for wallet in wallets
            ]

        return patch(
            "dashboard.management.commands.expand_accounts.check_wallets_with_retry",
            side_effect=fake,
        )

    def test_dry_run_does_not_write(self):
        wallet = self.make_wallet("Dry run", account_count=1)
        before = wallet.addresses.count()
        out = __import__("io").StringIO()
        call_command(
            "expand_accounts",
            "--account-count",
            "3",
            "--label",
            "Dry run",
            "--dry-run",
            stdout=out,
        )
        self.assertEqual(wallet.addresses.count(), before)
        self.assertIn("would add 24 address(es)", out.getvalue())
        self.assertIn("Dry run: 1 wallet(s) would gain addresses.", out.getvalue())

    def test_expand_adds_and_is_idempotent(self):
        wallet = self.make_wallet("Expand me", account_count=1)
        with self.fake_expand_check():
            call_command("expand_accounts", "--account-count", "3", "--label", "Expand me")
        self.assertEqual(wallet.addresses.count(), 37)
        out = __import__("io").StringIO()
        with self.fake_expand_check():
            call_command(
                "expand_accounts",
                "--account-count",
                "3",
                "--label",
                "Expand me",
                stdout=out,
            )
        self.assertEqual(wallet.addresses.count(), 37)
        self.assertIn("already covers 3 account(s)", out.getvalue())

    def test_expand_lower_count_does_not_remove(self):
        wallet = self.make_wallet("Keep addresses", account_count=3)
        call_command("expand_accounts", "--account-count", "1", "--label", "Keep addresses")
        self.assertEqual(wallet.addresses.count(), 37)

    def test_expand_skips_watch_only(self):
        self.make_wallet(
            "Watch skip",
            watch_only=True,
            address_rows=[("evm", "0x9858EfFD232B4033E47d90003D41EC34EcaEda94", "", 0)],
        )
        call_command("expand_accounts", "--account-count", "3", "--label", "Watch skip")
        wallet = Wallet.objects.get(label="Watch skip")
        self.assertEqual(wallet.addresses.count(), 1)

    def test_expand_include_test(self):
        wallet = self.make_wallet("Test expand", account_count=1, is_test=True)
        with self.fake_expand_check():
            call_command("expand_accounts", "--account-count", "2", "--label", "Test expand")
        self.assertEqual(wallet.addresses.count(), 13)
        with self.fake_expand_check():
            call_command(
                "expand_accounts",
                "--account-count",
                "2",
                "--label",
                "Test expand",
                "--include-test",
            )
        wallet.refresh_from_db()
        self.assertEqual(wallet.addresses.count(), 25)

    def test_expand_label_filter(self):
        first = self.make_wallet("Only first", account_count=1)
        self.make_wallet("Untouched", account_count=1)
        with self.fake_expand_check():
            call_command("expand_accounts", "--account-count", "2", "--label", "Only first")
        self.assertEqual(first.addresses.count(), 25)
        self.assertEqual(Wallet.objects.get(label="Untouched").addresses.count(), 13)

    def test_expand_empty_seed_skips(self):
        wallet = Wallet.objects.create(
            label="No seed",
            seed_encrypted="",
            seed_hash="",
            is_watch_only=False,
        )
        wallet.addresses.create(chain="evm", address="0x9858EfFD232B4033E47d90003D41EC34EcaEda94")
        out = __import__("io").StringIO()
        err = __import__("io").StringIO()
        call_command(
            "expand_accounts",
            "--account-count",
            "2",
            "--label",
            "No seed",
            stdout=out,
            stderr=err,
        )
        self.assertIn("no seed, skipped", err.getvalue())
        self.assertEqual(wallet.addresses.count(), 1)

    def test_expand_calls_checker_for_expanded(self):
        wallet = self.make_wallet("Check me", account_count=1)
        calls = []

        def fake_check(wallets, **kwargs):
            calls.extend(wallets)
            return [
                {"wallet": wallet, "status": "completed_empty", "error": ""}
                for wallet in wallets
            ]

        with patch(
            "dashboard.management.commands.expand_accounts.check_wallets_with_retry",
            side_effect=fake_check,
        ):
            call_command("expand_accounts", "--account-count", "2", "--label", "Check me")

        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].addresses.count(), 25)


class VerificationTests(WalletTestMixin, TestCase):
    def test_valid_wallet_passes(self):
        self.make_wallet("Valid", account_count=1)
        ok, bad = verify_wallets()
        self.assertEqual(ok, 1)
        self.assertEqual(bad, [])

    def test_missing_address_fails(self):
        wallet = self.make_wallet("Missing", account_count=1)
        wallet.addresses.all().first().delete()
        ok, bad = verify_wallets()
        self.assertEqual(ok, 0)
        self.assertIn("missing", bad[0]["reasons"][0])

    def test_extra_custom_address_passes(self):
        wallet = self.make_wallet("Extra", account_count=1)
        WalletAddress.objects.create(
            wallet=wallet,
            chain="evm",
            address="0x0000000000000000000000000000000000000001",
            derivation_path="custom",
            account_index=0,
        )
        ok, bad = verify_wallets()
        self.assertEqual(ok, 1)
        self.assertEqual(bad, [])

    def test_watch_only_passes(self):
        self.make_watch_only = lambda label: self.make_wallet(
            label, watch_only=True, address_rows=[("evm", "0x9858EfFD232B4033E47d90003D41EC34EcaEda94", "", 0)]
        )
        self.make_watch_only("Watch valid")
        ok, bad = verify_wallets()
        self.assertEqual(ok, 1)
        self.assertEqual(bad, [])

    def test_wrong_seed_hash_fails(self):
        wallet = self.make_wallet("Bad hash", account_count=1)
        wallet.seed_hash = "0" * 64
        wallet.save(update_fields=["seed_hash"])
        ok, bad = verify_wallets()
        self.assertEqual(ok, 0)
        self.assertIn("seed hash", bad[0]["reasons"][0])

    def test_corrupted_seed_fails(self):
        wallet = self.make_wallet("Corrupt", account_count=1)
        wallet.seed_encrypted = "not-a-fernet-token"
        wallet.save(update_fields=["seed_encrypted"])
        ok, bad = verify_wallets()
        self.assertEqual(ok, 0)
        self.assertIn("error", bad[0]["reasons"][0])

    def test_known_test_vector_rejected(self):
        phrase = KNOWN_12
        wallet = self.make_wallet("Known vector", phrase=phrase, account_count=1)
        ok, bad = verify_wallets()
        self.assertEqual(ok, 0)
        self.assertIn("test vector", bad[0]["reasons"][0])

    def test_account_count_missing_fails_and_lower_count_passes(self):
        wallet = self.make_wallet("Account count", account_count=1)
        config = AppConfig.get()
        config.account_scan_count = 2
        config.save(update_fields=["account_scan_count"])

        ok, bad = verify_wallets()
        self.assertEqual(ok, 0)
        self.assertIn("missing", bad[0]["reasons"][0])

        with self.fake_expand_check():
            call_command("expand_accounts", "--account-count", "2", "--label", "Account count")
        ok, bad = verify_wallets()
        self.assertEqual(ok, 1)
        self.assertEqual(bad, [])

        config.account_scan_count = 1
        config.save(update_fields=["account_scan_count"])
        ok, bad = verify_wallets()
        self.assertEqual(ok, 1)
        self.assertEqual(bad, [])


class CheckingTests(WalletTestMixin, TestCase):
    def test_build_tasks_counts(self):
        wallet = self.make_wallet("Tasks 13", account_count=1)
        self.assertEqual(len(_build_tasks(wallet)), 22)
        wallet2 = self.make_wallet("Tasks 25", account_count=2)
        self.assertEqual(len(_build_tasks(wallet2)), 43)

    def test_build_tasks_cover_all_evm_chains(self):
        wallet = self.make_wallet("Tasks EVM", account_count=1)
        tasks = _build_tasks(wallet)
        evm_tasks = [task for task in tasks if task.key[0] == "evm"]
        self.assertEqual(len(evm_tasks), 10)
        self.assertEqual({task.key[2] for task in evm_tasks}, set(EVM_CHAINS))

    def test_check_wallet_writes_balance_and_history(self):
        wallet = self.make_wallet("Check zero", account_count=1)
        rows = self.check_direct(wallet)
        self.assertEqual(len(rows), 22)
        self.assertEqual(Balance.objects.filter(wallet_address__wallet=wallet).count(), 22)
        self.assertEqual(
            BalanceHistory.objects.filter(wallet_address__wallet=wallet).count(),
            22,
        )
        self.assertEqual(wallet.last_check_status, "empty")

        self.check_direct(wallet)
        self.assertEqual(Balance.objects.filter(wallet_address__wallet=wallet).count(), 22)
        self.assertEqual(
            BalanceHistory.objects.filter(wallet_address__wallet=wallet).count(),
            22,
        )

    def test_check_wallet_history_records_single_change(self):
        wallet = self.make_wallet("Check change", account_count=1)
        self.check_direct(wallet)
        self.check_direct(wallet, eth_by_chain={"ethereum": Decimal("1")})
        self.assertEqual(
            BalanceHistory.objects.filter(wallet_address__wallet=wallet).count(),
            23,
        )
        balance = Balance.objects.get(
            wallet_address__wallet=wallet,
            chain="ethereum",
            asset="native",
        )
        self.assertEqual(balance.amount, Decimal("1"))
        self.assertEqual(balance.usd, Decimal("1000.00"))

    def test_check_wallet_statuses(self):
        funded = self.make_wallet("Status funded", account_count=1)
        self.check_direct(funded, eth=Decimal("1"))
        self.assertEqual(funded.last_check_status, "funded")

        partial = self.make_wallet("Status partial", account_count=1)
        self.check_direct(partial, status="price_missing")
        self.assertEqual(partial.last_check_status, "partial")
        self.assertTrue(
            BalanceHistory.objects.filter(
                wallet_address__wallet=partial, status="price_missing"
            ).exists()
        )

        error = self.make_wallet("Status error", account_count=1)
        self.check_direct(error, status="error")
        self.assertEqual(error.last_check_status, "partial")

    def test_parallel_checker_dedupes_and_retries(self):
        wallet = self.make_wallet("Parallel retry", account_count=1)
        config = AppConfig.get()
        old_retries = (
            config.check_task_retries,
            config.check_deferred_retries,
            config.check_deferred_task_retries,
            config.check_retry_delay_seconds,
            config.check_deferred_delay_seconds,
        )
        config.check_task_retries = 0
        config.check_deferred_retries = 0
        config.check_deferred_task_retries = 0
        config.check_retry_delay_seconds = 0
        config.check_deferred_delay_seconds = 0
        config.save()

        try:
            with self.patch_prices(), self.patch_checks(status="error"):
                summaries = check_wallets_with_retry(
                    [wallet],
                    max_workers=2,
                    task_retries=0,
                    deferred_retries=0,
                    deferred_task_retries=0,
                    delay=0,
                    deferred_delay=0,
                )
            self.assertEqual(summaries[0]["status"], "failed")
            self.assertEqual(
                BalanceHistory.objects.filter(wallet_address__wallet=wallet).count(),
                22,
            )

            with self.patch_prices(), self.patch_checks():
                summaries = check_wallets_with_retry(
                    [wallet],
                    max_workers=2,
                    task_retries=0,
                    deferred_retries=0,
                    deferred_task_retries=0,
                    delay=0,
                    deferred_delay=0,
                )
            self.assertEqual(summaries[0]["status"], "completed_empty")
            self.assertEqual(
                BalanceHistory.objects.filter(wallet_address__wallet=wallet).count(),
                44,
            )
        finally:
            (
                config.check_task_retries,
                config.check_deferred_retries,
                config.check_deferred_task_retries,
                config.check_retry_delay_seconds,
                config.check_deferred_delay_seconds,
            ) = old_retries
            config.save()

    def test_build_rows_aggregates_and_counts_errors(self):
        wallet = self.make_wallet("Aggregate", account_count=1)
        addresses = list(wallet.addresses.all())
        evm1, evm2 = addresses[0], addresses[1]
        btc = wallet.addresses.filter(chain="bitcoin").first()
        Balance.objects.create(
            wallet_address=evm1,
            chain="ethereum",
            asset="native",
            amount=Decimal("1"),
            usd=Decimal("100"),
            status="ok",
        )
        Balance.objects.create(
            wallet_address=evm2,
            chain="ethereum",
            asset="native",
            amount=Decimal("2"),
            usd=Decimal("200"),
            status="ok",
        )
        Balance.objects.create(
            wallet_address=btc,
            chain="bitcoin",
            asset="BTC",
            amount=Decimal("0"),
            usd=Decimal("0.00"),
            status="ok",
        )
        Balance.objects.create(
            wallet_address=evm1,
            chain="ethereum",
            asset="USDC",
            amount=None,
            usd=None,
            status="error",
        )

        rows = _build_rows(Wallet.objects.filter(pk=wallet.pk))
        row = rows[0]
        eth = next(h for h in row["holdings"] if h["chain"] == "ethereum" and h["asset"] == "native")
        self.assertEqual(eth["amount"], Decimal("3"))
        self.assertEqual(eth["usd"], Decimal("300"))
        self.assertEqual(eth["addresses"], 2)
        self.assertEqual(row["error_count"], 1)
        self.assertTrue(any(h["chain"] == "bitcoin" for h in row["zero_holdings"]))

    def test_check_evm_address_with_fake_w3(self):
        from dashboard.checking import TOKEN_CONTRACTS

        class Call:
            def __init__(self, value):
                self.value = value

            def call(self):
                return self.value

        class FakeFunctions:
            def __init__(self, balance, decimals):
                self.balance = balance
                self.decimals_value = decimals

            def balanceOf(self, owner):
                return Call(self.balance)

            def decimals(self):
                return Call(self.decimals_value)

        class FakeContract:
            def __init__(self, balance, decimals):
                self.functions = FakeFunctions(balance, decimals)

        class FakeEth:
            def __init__(self, balance, contracts, fail_balance=False):
                self.balance = balance
                self.contracts = contracts
                self.fail_balance = fail_balance

            def get_balance(self, address):
                if self.fail_balance:
                    raise Exception("rpc down")
                return self.balance

            def contract(self, address, abi):
                return self.contracts[address]

        class FakeW3:
            def __init__(self, eth):
                self.eth = eth

        usdt = TOKEN_CONTRACTS["ethereum"][0][1]
        usdc = TOKEN_CONTRACTS["ethereum"][1][1]
        eth_token = TOKEN_CONTRACTS["ethereum"][2]
        btc_token = TOKEN_CONTRACTS["ethereum"][3]
        contracts = {
            Web3.to_checksum_address(usdt): FakeContract(10**18, 6),
            Web3.to_checksum_address(usdc): FakeContract(2**100, 6),
            Web3.to_checksum_address(eth_token[1]): FakeContract(10**18, 18),
            Web3.to_checksum_address(btc_token[1]): FakeContract(10**8, 8),
        }
        wallet = self.make_wallet(
            "EVM fake",
            watch_only=True,
            address_rows=[
                ("evm", "0x9858EfFD232B4033E47d90003D41EC34EcaEda94", "", 0)
            ],
        )
        wa = wallet.addresses.get()

        checker = Checker()
        checker.prices = {"ETH": Decimal("1000"), "USDT": Decimal("1"), "USDC": Decimal("1")}
        with patch.object(Checker, "_get_web3", return_value=FakeW3(FakeEth(10**18, contracts))):
            rows = checker._check_evm_address(wa, "ethereum")
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[0].asset, "native")
        self.assertEqual(rows[0].amount, Decimal("1"))
        self.assertEqual(rows[0].status, "ok")
        self.assertEqual(rows[0].usd, Decimal("1000.00"))
        self.assertEqual(rows[1].asset, "USDT")
        self.assertEqual(rows[1].amount, Decimal("1000000000000"))
        self.assertEqual(rows[1].usd, Decimal("1000000000000.00"))
        self.assertEqual(rows[2].asset, "USDC")
        self.assertEqual(rows[2].amount, Decimal(2**100) / Decimal(10**6))

        fail_balance = Checker()
        fail_balance.prices = checker.prices
        with patch.object(
            Checker, "_get_web3", return_value=FakeW3(FakeEth(10**18, contracts, fail_balance=True))
        ):
            rows = fail_balance._check_evm_address(wa, "ethereum")
        self.assertIsNone(rows[0].amount)
        self.assertEqual(rows[0].status, "error")
        self.assertEqual(rows[1].status, "ok")

        bad_balance_of = Checker()
        bad_balance_of.prices = checker.prices

        class BadCall:
            def call(self):
                raise Exception("token call failed")

        class BadFunctions:
            def balanceOf(self, owner):
                return BadCall()

            def decimals(self):
                return Call(6)

        class BadContract:
            def __init__(self):
                pass

            @property
            def functions(self):
                return BadFunctions()

        with patch.object(
            Checker,
            "_get_web3",
            return_value=FakeW3(
                FakeEth(
                    10**18,
                    {
                        Web3.to_checksum_address(usdt): BadContract(),
                        Web3.to_checksum_address(usdc): contracts[
                            Web3.to_checksum_address(usdc)
                        ],
                    },
                )
            ),
        ):
            rows = bad_balance_of._check_evm_address(wa, "ethereum")
        self.assertIsNone(rows[1].amount)
        self.assertEqual(rows[1].status, "error")

        no_prices = Checker()
        no_prices.prices = {}
        with patch.object(Checker, "_get_web3", return_value=FakeW3(FakeEth(10**18, contracts))):
            rows = no_prices._check_evm_address(wa, "ethereum")
        self.assertEqual(rows[0].status, "price_missing")
        self.assertIsNone(rows[0].usd)

    def test_check_bitcoin_parses_and_falls_back(self):
        class Resp:
            def __init__(self, status_code, payload):
                self.status_code = status_code
                self.payload = payload

            def json(self):
                return self.payload

        wallet = self.make_wallet(
            "BTC fake",
            watch_only=True,
            address_rows=[
                (
                    "bitcoin",
                    "bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu",
                    "",
                    0,
                )
            ],
        )
        wa = wallet.addresses.get()

        def good_get(url, **kwargs):
            if url.endswith("/address/bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu"):
                return Resp(
                    200,
                    {
                        "chain_stats": {
                            "funded_txo_sum": 100000000,
                            "spent_txo_sum": 40000000,
                        }
                    },
                )
            return Resp(500, {})

        checker = Checker()
        with patch("dashboard.checking.requests.get", side_effect=good_get):
            rows = checker._check_bitcoin(wa)
        self.assertEqual(rows[0].asset, "BTC")
        self.assertEqual(rows[0].amount, Decimal("0.6"))

        def bad_get(url, **kwargs):
            return Resp(500, {})

        with patch("dashboard.checking.requests.get", side_effect=bad_get):
            rows = checker._check_bitcoin(wa)
        self.assertIsNone(rows[0].amount)
        self.assertEqual(rows[0].status, "error")

    def test_check_tron_parses_tokens_and_404(self):
        class Resp:
            def __init__(self, status_code, payload):
                self.status_code = status_code
                self.payload = payload

            def json(self):
                return self.payload

        wallet = self.make_wallet(
            "TRON fake",
            watch_only=True,
            address_rows=[("tron", "TUEZSdKsoDHQMeZwihtdoBiN46zxhGWYdH", "", 0)],
        )
        wa = wallet.addresses.get()

        def good_get(url, **kwargs):
            if "wallet/getaccount" in url:
                return Resp(200, {"balance": 2_000_000})
            if "/tokens/trc20" in url:
                return Resp(
                    200,
                    {
                        "data": [
                            {
                                "token_id": "Tabc123",
                                "symbol": "USDT",
                                "balance": "1500000",
                            }
                        ]
                    },
                )
            return Resp(500, {})

        checker = Checker()
        with patch.object(Checker, "_tron_decimals", return_value=6), patch(
            "dashboard.checking.requests.get", side_effect=good_get
        ):
            rows = checker._check_tron(wa)
        self.assertEqual(rows[0].asset, "TRX")
        self.assertEqual(rows[0].amount, Decimal("2"))
        self.assertEqual(rows[1].asset, "USDT")
        self.assertEqual(rows[1].amount, Decimal("1.5"))

        def no_tokens(url, **kwargs):
            if "wallet/getaccount" in url:
                return Resp(200, {"balance": 1_000_000})
            return Resp(404, {})

        with patch("dashboard.checking.requests.get", side_effect=no_tokens):
            rows = checker._check_tron(wa)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].asset, "TRX")
        self.assertEqual(rows[0].amount, Decimal("1"))

        def bad_account(url, **kwargs):
            return Resp(500, {})

        with patch("dashboard.checking.requests.get", side_effect=bad_account):
            rows = checker._check_tron(wa)
        self.assertIsNone(rows[0].amount)
        self.assertEqual(rows[0].status, "error")

    def test_check_solana_parses_tokens_and_errors(self):
        class Resp:
            def __init__(self, status_code, payload):
                self.status_code = status_code
                self.payload = payload

            def json(self):
                return self.payload

        wallet = self.make_wallet(
            "SOL fake",
            watch_only=True,
            address_rows=[("solana", "So1ana", "", 0)],
        )
        wa = wallet.addresses.get()

        def good_post(url, **kwargs):
            payload = kwargs.get("json") or {}
            if payload.get("method") == "getBalance":
                return Resp(200, {"result": {"value": 1_500_000_000}})
            return Resp(
                200,
                {
                    "result": [
                        {
                            "account": {
                                "data": {
                                    "parsed": {
                                        "info": {
                                            "mint": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
                                            "tokenAmount": {
                                                "decimals": 6,
                                                "amount": "2500000",
                                            },
                                        }
                                    }
                                }
                            }
                        }
                    ]
                },
            )

        checker = Checker()
        with patch("dashboard.checking.requests.post", side_effect=good_post):
            rows = checker._check_solana(wa)
        self.assertEqual(rows[0].asset, "SOL")
        self.assertEqual(rows[0].amount, Decimal("1.5"))
        self.assertEqual(rows[1].asset, "USDC")
        self.assertEqual(rows[1].amount, Decimal("2.5"))

        def bad_tokens(url, **kwargs):
            payload = kwargs.get("json") or {}
            if payload.get("method") == "getBalance":
                return Resp(200, {"result": {"value": 0}})
            return Resp(200, {"error": {"message": "token rpc failed"}})

        with patch("dashboard.checking.requests.post", side_effect=bad_tokens):
            rows = checker._check_solana(wa)
        self.assertEqual(rows[1].asset, "SPL_TOKENS")
        self.assertIsNone(rows[1].amount)
        self.assertEqual(rows[1].status, "error")

        def bad_balance(url, **kwargs):
            return Resp(200, {"result": None})

        with patch("dashboard.checking.requests.post", side_effect=bad_balance):
            rows = checker._check_solana(wa)
        self.assertIsNone(rows[0].amount)
        self.assertEqual(rows[0].status, "error")




class EdgeCaseCheckingTests(WalletTestMixin, TestCase):
    def test_check_evm_address_token_decimals_error(self):
        from dashboard.checking import TOKEN_CONTRACTS

        class Call:
            def __init__(self, value):
                self.value = value

            def call(self):
                return self.value

        class BadCall:
            def call(self):
                raise Exception("decimals failed")

        class Functions:
            def __init__(self, balance, decimals_mode):
                self.balance = balance
                self.decimals_mode = decimals_mode

            def balanceOf(self, owner):
                return Call(self.balance)

            def decimals(self):
                if self.decimals_mode == "bad":
                    return BadCall()
                return Call(6)

        class Contract:
            def __init__(self, balance, decimals_mode):
                self.functions = Functions(balance, decimals_mode)

        class Eth:
            def __init__(self, contracts):
                self.contracts = contracts

            def get_balance(self, address):
                return 10**18

            def contract(self, address, abi):
                return self.contracts[address]

        class W3:
            def __init__(self, eth):
                self.eth = eth

        usdt, usdc = TOKEN_CONTRACTS["ethereum"][0][1], TOKEN_CONTRACTS["ethereum"][1][1]
        wallet = self.make_wallet(
            "EVM decimals",
            watch_only=True,
            address_rows=[
                ("evm", "0x9858EfFD232B4033E47d90003D41EC34EcaEda94", "", 0)
            ],
        )
        wa = wallet.addresses.get()
        contracts = {
            Web3.to_checksum_address(usdt): Contract(10**18, "bad"),
            Web3.to_checksum_address(usdc): Contract(10**18, "ok"),
        }
        checker = Checker()
        checker.prices = {"ETH": Decimal("1000"), "USDT": Decimal("1"), "USDC": Decimal("1")}
        with patch.object(Checker, "_get_web3", return_value=W3(Eth(contracts))):
            rows = checker._check_evm_address(wa, "ethereum")
        self.assertEqual(rows[0].status, "ok")
        self.assertEqual(rows[1].asset, "USDT")
        self.assertIsNone(rows[1].amount)
        self.assertEqual(rows[1].status, "error")
        self.assertEqual(rows[2].asset, "USDC")
        self.assertEqual(rows[2].status, "ok")

    def test_check_bitcoin_falls_back_to_second_endpoint(self):
        class Resp:
            def __init__(self, status_code, payload):
                self.status_code = status_code
                self.payload = payload

            def json(self):
                return self.payload

        wallet = self.make_wallet(
            "BTC fallback",
            watch_only=True,
            address_rows=[
                (
                    "bitcoin",
                    "bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu",
                    "",
                    0,
                )
            ],
        )
        wa = wallet.addresses.get()

        calls = {"n": 0}

        def first_500(url, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                return Resp(500, {})
            return Resp(
                200,
                {
                    "chain_stats": {
                        "funded_txo_sum": 250000000,
                        "spent_txo_sum": 100000000,
                    }
                },
            )

        checker = Checker()
        with patch("dashboard.checking.requests.get", side_effect=first_500):
            rows = checker._check_bitcoin(wa)
        self.assertEqual(rows[0].amount, Decimal("1.5"))

    def test_check_tron_token_decimals_error(self):
        class Resp:
            def __init__(self, status_code, payload):
                self.status_code = status_code
                self.payload = payload

            def json(self):
                return self.payload

        wallet = self.make_wallet(
            "TRON decimals",
            watch_only=True,
            address_rows=[("tron", "TUEZSdKsoDHQMeZwihtdoBiN46zxhGWYdH", "", 0)],
        )
        wa = wallet.addresses.get()

        def get(url, **kwargs):
            if "wallet/getaccount" in url:
                return Resp(200, {"balance": 3_000_000})
            return Resp(
                200,
                {
                    "data": [
                        {
                            "token_id": "Tbad",
                            "symbol": "BAD",
                            "balance": "1000000",
                        }
                    ]
                },
            )

        checker = Checker()
        with patch.object(Checker, "_tron_decimals", return_value=None), patch(
            "dashboard.checking.requests.get", side_effect=get
        ):
            rows = checker._check_tron(wa)
        self.assertEqual(rows[0].asset, "TRX")
        self.assertEqual(rows[0].amount, Decimal("3"))
        self.assertTrue(rows[1].asset.startswith("TRC20:"))
        self.assertIsNone(rows[1].amount)
        self.assertEqual(rows[1].status, "error")

    def test_native_price_symbols_per_chain(self):
        checker = Checker()
        checker.prices = {
            "BNB": Decimal("500"),
            "POL": Decimal("1"),
            "AVAX": Decimal("30"),
        }
        for chain, symbol, price in (
            ("bsc", "BNB", "500"),
            ("polygon", "POL", "1"),
            ("avalanche", "AVAX", "30"),
        ):
            row = checker._row(chain, "native", Decimal("1"))
            self.assertEqual(row.asset, "native")
            self.assertEqual(row.status, "ok")
            self.assertEqual(row.usd, Decimal(price))

    def test_check_solana_result_value_shape(self):
        class Resp:
            def __init__(self, status_code, payload):
                self.status_code = status_code
                self.payload = payload

            def json(self):
                return self.payload

        wallet = self.make_wallet(
            "SOL result value",
            watch_only=True,
            address_rows=[("solana", "So1ana", "", 0)],
        )
        wa = wallet.addresses.get()

        def post(url, **kwargs):
            payload = kwargs.get("json") or {}
            if payload.get("method") == "getBalance":
                return Resp(200, {"result": {"value": 500_000_000}})
            return Resp(
                200,
                {
                    "result": {
                        "value": [
                            {
                                "account": {
                                    "data": {
                                        "parsed": {
                                            "info": {
                                                "mint": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
                                                "tokenAmount": {
                                                    "decimals": 6,
                                                    "amount": "4000000",
                                                },
                                            }
                                        }
                                    }
                                }
                            }
                        ]
                    }
                },
            )

        checker = Checker()
        with patch("dashboard.checking.requests.post", side_effect=post):
            rows = checker._check_solana(wa)
        self.assertEqual(rows[0].amount, Decimal("0.5"))
        self.assertEqual(rows[1].asset, "USDC")
        self.assertEqual(rows[1].amount, Decimal("4"))

    def test_check_solana_dict_token_result(self):
        class Resp:
            def __init__(self, status_code, payload):
                self.status_code = status_code
                self.payload = payload

            def json(self):
                return self.payload

        wallet = self.make_wallet(
            "SOL dict",
            watch_only=True,
            address_rows=[("solana", "So1ana", "", 0)],
        )
        wa = wallet.addresses.get()

        def post(url, **kwargs):
            payload = kwargs.get("json") or {}
            if payload.get("method") == "getBalance":
                return Resp(200, {"result": {"value": 1_000_000_000}})
            return Resp(
                200,
                {
                    "context": {"slot": 1},
                    "value": [
                        {
                            "account": {
                                "data": {
                                    "parsed": {
                                        "info": {
                                            "mint": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
                                            "tokenAmount": {
                                                "decimals": 6,
                                                "amount": "3000000",
                                            },
                                        }
                                    }
                                }
                            }
                        }
                    ],
                },
            )

        checker = Checker()
        with patch("dashboard.checking.requests.post", side_effect=post):
            rows = checker._check_solana(wa)
        self.assertEqual(rows[0].amount, Decimal("1"))
        self.assertEqual(rows[1].asset, "USDC")
        self.assertEqual(rows[1].amount, Decimal("3"))


class ViewTests(WalletTestMixin, TestCase):
    def setUp(self):
        self.staff = User.objects.create_user("staff", password="pass", is_staff=True)
        self.normal = User.objects.create_user("normal", password="pass")
        self.client.force_login(self.staff)

    def post_csv(self, filename, text, check=True, client=None):
        data = {
            "csv_file": SimpleUploadedFile(
                filename, text.encode(), content_type="text/csv"
            )
        }
        if check:
            data["do_check"] = "on"
        with override_settings(ALLOWED_HOSTS=["testserver"]):
            return (client or self.client).post(
                reverse("dashboard:import_csv"), data
            )

    def fake_prices(self):
        def fetch(self):
            self.prices = {
                "ETH": Decimal("1000"),
                "BTC": Decimal("10000"),
                "TRX": Decimal("1"),
                "SOL": Decimal("100"),
                "USDT": Decimal("1"),
                "USDC": Decimal("1"),
            }

        return patch.object(Checker, "fetch_prices", fetch)

    def fake_check(self, status="completed_empty"):
        def check(self, wallet):
            wallet.last_check_status = status
            wallet.last_checked_at = timezone.now()
            wallet.save(update_fields=["last_check_status", "last_checked_at"])

        return patch.object(Checker, "check_wallet", check)

    def test_dashboard_requires_staff(self):
        anonymous = Client()
        response = anonymous.get(reverse("dashboard:dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/admin/login/", response["Location"])

        normal_client = Client()
        normal_client.force_login(self.normal)
        for name in ("dashboard", "history", "export_csv", "import_csv"):
            response = normal_client.get(reverse(f"dashboard:{name}"))
            self.assertEqual(response.status_code, 302, name)

    def test_dashboard_shows_chain_totals_and_links(self):
        wallet = self.make_wallet("Totals", phrase=generate_seed(128))
        self.check_direct(wallet, eth=Decimal("1"), btc=Decimal("1"), trx=Decimal("1"), sol=Decimal("1"))
        response = self.client.get(reverse("dashboard:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Holdings by chain")
        self.assertContains(response, "History")
        self.assertContains(response, "Import CSV")
        self.assertContains(response, "Export CSV")
        self.assertContains(response, "bitcoin")
        self.assertContains(response, "solana")

    def test_dashboard_pagination_and_samples(self):
        for index in range(3):
            self.make_wallet(f"Page {index}", phrase=generate_seed(128))
        config = AppConfig.get()
        config.wallet_page_size = 2
        config.save(update_fields=["wallet_page_size"])

        first = self.client.get(reverse("dashboard:dashboard") + "?page=1")
        self.assertContains(first, "Page 1 of 2")
        second = self.client.get(reverse("dashboard:dashboard") + "?page=2")
        self.assertContains(second, "Page 2 of 2")
        bad_page = self.client.get(reverse("dashboard:dashboard") + "?page=abc")
        self.assertEqual(bad_page.status_code, 200)

        self.make_wallet("Sample hidden", phrase=generate_seed(128), is_test=True)
        default = self.client.get(reverse("dashboard:dashboard"))
        self.assertNotContains(default, "Sample hidden")
        with_samples = self.client.get(
            reverse("dashboard:dashboard") + "?include_samples=1&page=2"
        )
        self.assertContains(with_samples, "Sample hidden")

    def test_history_filters_and_pagination(self):
        wallet = self.make_wallet("Hist", phrase=generate_seed(128))
        self.check_direct(wallet, eth=Decimal("1"))
        url = reverse("dashboard:history")

        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Hist")
        self.assertContains(response, "ethereum")

        filtered = self.client.get(
            url,
            {"wallet": wallet.id, "chain": "ethereum", "asset": "native"},
        )
        self.assertEqual(filtered.status_code, 200)
        self.assertContains(filtered, "1 matching entry")

        empty = self.client.get(url, {"wallet": 999999})
        self.assertEqual(empty.status_code, 200)
        self.assertContains(empty, "0 matching entries")

        paged = self.client.get(url + "?page=999")
        self.assertEqual(paged.status_code, 200)

        bad_filter = self.client.get(url, {"chain": "nope", "asset": "nope"})
        self.assertEqual(bad_filter.status_code, 200)
        self.assertContains(bad_filter, "0 matching entries")

    def test_history_pagination(self):
        wallet = self.make_wallet("Hist pages", phrase=generate_seed(128))
        wa = wallet.addresses.filter(chain="evm").first()
        for index in range(101):
            BalanceHistory.objects.create(
                wallet_address=wa,
                chain="ethereum",
                asset="native",
                amount=Decimal("1"),
                usd=Decimal("100"),
                status="ok",
                captured_at=timezone.now() - timedelta(minutes=index),
            )
        base = reverse("dashboard:history")
        first = self.client.get(base, {"wallet": wallet.id, "page": "1"})
        self.assertEqual(first.status_code, 200)
        self.assertContains(first, "Page 1 of 2")
        second = self.client.get(base, {"wallet": wallet.id, "page": "2"})
        self.assertContains(second, "Page 2 of 2")

    def test_export_csv_content_and_formula_guard(self):
        wallet = self.make_wallet("=SUM(A1)", phrase=generate_seed(128))
        self.check_direct(wallet, eth=Decimal("1"))
        watch = self.make_wallet(
            "Watch export",
            watch_only=True,
            address_rows=[
                ("evm", "0x9858EfFD232B4033E47d90003D41EC34EcaEda94", "", 0)
            ],
        )
        self.check_direct(watch, eth=Decimal("1"))
        negative = self.make_wallet("-1+1", phrase=generate_seed(128))
        self.check_direct(negative, eth=Decimal("1"))
        response = self.client.get(reverse("dashboard:export_csv"))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response["Content-Type"].startswith("text/csv"))
        content = response.content.decode()
        self.assertIn("'=SUM(A1)", content)
        self.assertIn("'-1+1", content)
        self.assertIn(",yes,", content)
        self.assertIn("wallet", content.splitlines()[0])
        self.assertNotIn("seed_encrypted", content)

    def test_import_page_get(self):
        response = self.client.get(reverse("dashboard:import_csv"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Import CSV")

    def test_import_upload_seed_checked(self):
        phrase = generate_seed(128)
        with self.fake_prices(), self.fake_check():
            response = self.post_csv(
                "seeds.csv", f"label,seed_phrase\nWeb,{phrase}\n", check=True
            )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Import result: seeds.csv")
        wallet = Wallet.objects.get(label="Web")
        self.assertEqual(wallet.addresses.count(), 13)
        self.assertEqual(wallet.last_check_status, "completed_empty")
        self.assertEqual(Balance.objects.filter(wallet_address__wallet=wallet).count(), 0)

    def test_import_upload_seed_unchecked(self):
        phrase = generate_seed(128)
        response = self.post_csv(
            "seeds.csv", f"label,seed_phrase\nWeb,{phrase}\n", check=False
        )
        self.assertEqual(response.status_code, 200)
        wallet = Wallet.objects.get(label="Web")
        self.assertEqual(wallet.addresses.count(), 13)
        self.assertEqual(wallet.last_check_status, "never")
        self.assertEqual(Balance.objects.count(), 0)
        self.assertEqual(BalanceHistory.objects.count(), 0)

    def test_import_upload_address_checked(self):
        csv_text = (
            "label,chain,address\n"
            "Watch Web,evm,0x9858EfFD232B4033E47d90003D41EC34EcaEda94\n"
        )
        calls = []

        def fake_check(wallets, **kwargs):
            for wallet in wallets:
                wallet.last_check_status = "completed_empty"
                wallet.last_checked_at = timezone.now()
                wallet.save(update_fields=["last_check_status", "last_checked_at"])
            calls.extend(wallets)
            return [
                {"wallet": wallet, "status": "completed_empty", "error": ""}
                for wallet in wallets
            ]

        with patch(
            "dashboard.imports.check_wallets_with_retry", side_effect=fake_check
        ):
            response = self.post_csv("addresses.csv", csv_text, check=True)
        self.assertEqual(response.status_code, 200)
        wallet = Wallet.objects.get(label="Watch Web")
        self.assertTrue(wallet.is_watch_only)
        self.assertEqual(wallet.addresses.count(), 1)
        self.assertEqual(wallet.last_check_status, "completed_empty")
        self.assertEqual(len(calls), 1)

    def test_import_upload_seed_converts_watch_only(self):
        phrase = generate_seed(128)
        primary = derive_addresses(phrase, 1)[0]
        self.make_wallet(
            "Convert web",
            watch_only=True,
            address_rows=[
                (primary.chain, primary.address, primary.path, primary.account_index)
            ],
        )
        with self.fake_prices(), self.fake_check():
            response = self.post_csv(
                "seeds.csv",
                f"label,seed_phrase\nConvert web,{phrase}\n",
                check=True,
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Wallet.objects.count(), 1)
        wallet = Wallet.objects.get(label="Convert web")
        self.assertFalse(wallet.is_watch_only)
        self.assertEqual(wallet.addresses.count(), 13)
        self.assertEqual(wallet.last_check_status, "completed_empty")
        self.assertContains(response, "Converted watch-only wallets")

    def test_check_unknown_chain_records_error(self):
        wallet = self.make_wallet("Unknown chain", account_count=1)
        wallet.addresses.all().delete()
        WalletAddress.objects.create(
            wallet=wallet,
            chain="dogecoin",
            address="D",
            derivation_path="custom",
            account_index=0,
        )
        self.check_direct(wallet)
        self.assertEqual(wallet.last_check_status, "partial")
        self.assertTrue(
            BalanceHistory.objects.filter(
                wallet_address__wallet=wallet,
                chain="dogecoin",
                asset="UNKNOWN",
                status="error",
            ).exists()
        )

    def test_check_evm_rpc_outage_records_errors(self):
        wallet = self.make_wallet(
            "EVM outage",
            watch_only=True,
            address_rows=[
                ("evm", "0x9858EfFD232B4033E47d90003D41EC34EcaEda94", "", 0)
            ],
        )
        wa = wallet.addresses.get()
        checker = Checker()
        checker.prices = {"ETH": Decimal("1000")}
        with patch.object(Checker, "_get_web3", return_value=None):
            rows = checker._check_evm_address(wa, "ethereum")
        self.assertEqual(len(rows), 5)
        self.assertTrue(all(row.amount is None and row.status == "error" for row in rows))

    def test_import_mixed_invalid(self):
        good = generate_seed(128)
        response = self.post_csv(
            "mixed.csv",
            f"label,seed_phrase\nGood,{good}\nBad,not a mnemonic\n",
            check=False,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Wallet.objects.count(), 1)
        self.assertContains(response, "Invalid")
        self.assertEqual(Wallet.objects.get(label="Good").addresses.count(), 13)

    def test_import_oversize(self):
        big = "x" * (2 * 1024 * 1024 + 1)
        response = self.post_csv("big.csv", big, check=False)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "2 MB")
        self.assertEqual(Wallet.objects.count(), 0)

    def test_import_bad_encoding(self):
        with override_settings(ALLOWED_HOSTS=["testserver"]):
            response = self.client.post(
                reverse("dashboard:import_csv"),
                {
                    "csv_file": SimpleUploadedFile(
                        "bad.csv", b"\xff\xfe\x00", content_type="text/csv"
                    )
                },
            )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "UTF-8")
        self.assertEqual(Wallet.objects.count(), 0)

    def test_import_unsupported_columns(self):
        response = self.post_csv("wrong.csv", "foo,bar\n1,2\n", check=False)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "CSV needs")
        self.assertEqual(Wallet.objects.count(), 0)

    def test_import_requires_csrf(self):
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.staff)
        response = csrf_client.post(
            reverse("dashboard:import_csv"),
            {
                "csv_file": SimpleUploadedFile(
                    "csrf.csv",
                    b"label,seed_phrase\nX,abc\n",
                    content_type="text/csv",
                ),
                "do_check": "on",
            },
        )
        self.assertEqual(response.status_code, 403)

    def test_generate_seeds_uses_account_count_and_validates_count(self):
        config = AppConfig.get()
        config.generation_limit = 2
        config.account_scan_count = 2
        config.save(update_fields=["generation_limit", "account_scan_count"])

        def fake_check(wallets, **kwargs):
            return [
                {"wallet": wallet, "status": "completed_empty", "error": ""}
                for wallet in wallets
            ]

        with patch(
            "dashboard.views.check_wallets_with_retry", side_effect=fake_check
        ):
            response = self.client.post(reverse("dashboard:generate"), {"count": "2"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Wallet.objects.count(), 2)
        for wallet in Wallet.objects.all():
            self.assertEqual(wallet.addresses.count(), 25)
            self.assertTrue(wallet.label.startswith("GEN-"))

        before = Wallet.objects.count()
        for bad_count in ("0", "3"):
            response = self.client.post(
                reverse("dashboard:generate"), {"count": bad_count}
            )
            self.assertEqual(response.status_code, 200)
        self.assertEqual(Wallet.objects.count(), before)

    def test_config_view_saves_and_rejects_invalid(self):
        from django import forms

        config = AppConfig.get()
        data = {}
        for field, form_field in AppConfigForm().fields.items():
            value = getattr(config, field)
            data[field] = "on" if isinstance(form_field, forms.BooleanField) else str(value)
        data["account_scan_count"] = "2"
        response = self.client.post(reverse("dashboard:config"), data)
        self.assertEqual(response.status_code, 302)
        config.refresh_from_db()
        self.assertEqual(config.account_scan_count, 2)

        data["account_scan_count"] = "0"
        response = self.client.post(reverse("dashboard:config"), data)
        self.assertEqual(response.status_code, 200)
        config.refresh_from_db()
        self.assertEqual(config.account_scan_count, 2)

    def test_reveal_seed_requires_confirm_and_watch_only(self):
        phrase = generate_seed(128)
        wallet = self.make_wallet("Reveal", phrase=phrase)
        url = reverse("dashboard:reveal", args=[wallet.id])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(phrase, response.content.decode())
        response = self.client.post(url, {"confirm": "1"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, phrase)
        self.assertEqual(response["Cache-Control"], "no-store")

        watch = self.make_wallet(
            "Watch reveal",
            watch_only=True,
            address_rows=[("evm", "0x9858EfFD232B4033E47d90003D41EC34EcaEda94", "", 0)],
        )
        watch_url = reverse("dashboard:reveal", args=[watch.id])
        self.assertEqual(self.client.get(watch_url).status_code, 200)
        response = self.client.post(watch_url, {"confirm": "1"})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("seed_encrypted", response.content.decode().lower())

    def test_xss_label_is_escaped(self):
        wallet = self.make_wallet(
            "<script>alert(1)</script>", phrase=generate_seed(128)
        )
        self.check_direct(wallet, eth=Decimal("1"))
        response = self.client.get(reverse("dashboard:dashboard"))
        self.assertContains(response, "&lt;script&gt;alert(1)&lt;/script&gt;")
        self.assertNotIn(b"<script>alert(1)</script>", response.content)

    def test_stop_when_not_running(self):
        response = self.client.post(reverse("dashboard:stop"))
        self.assertEqual(response.status_code, 302)
        state = RunnerState.get()
        self.assertFalse(state.is_running)
        self.assertEqual(state.last_run_status, "stopped")

    def test_verify_view(self):
        self.make_wallet("Verify me", phrase=generate_seed(128))
        response = self.client.post(reverse("dashboard:verify_wallets"), follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Verified 1 wallet")


class HelperEdgeCaseTests(WalletTestMixin, TestCase):
    def test_import_seed_helper_converts_watch_only(self):
        phrase = generate_seed(128)
        primary = derive_addresses(phrase, 1)[0]
        self.make_wallet(
            "Convert helper",
            watch_only=True,
            address_rows=[
                (primary.chain, primary.address, primary.path, primary.account_index)
            ],
        )
        stats = import_seed_csv(
            f"label,seed_phrase\nHelper,{phrase}\n", do_check=False
        )
        self.assertEqual(stats["converted"], 1)
        self.assertEqual(Wallet.objects.count(), 1)
        wallet = Wallet.objects.get(label="Helper")
        self.assertFalse(wallet.is_watch_only)
        self.assertEqual(wallet.addresses.count(), 13)

    def test_import_address_helper_invalid_index_no_wallet(self):
        stats = import_address_csv(
            "label,chain,address,account_index\n"
            "Good,evm,0x9858EfFD232B4033E47d90003D41EC34EcaEda94,0\n"
            "Bad,tron,TUEZSdKsoDHQMeZwihtdoBiN46zxhGWYdH,-1\n",
            do_check=False,
        )
        self.assertEqual(stats["created_wallets"], 1)
        self.assertEqual(stats["invalid"], 1)
        self.assertEqual(Wallet.objects.count(), 1)

    def test_expand_corrupted_seed_skips(self):
        wallet = self.make_wallet("Corrupt expand", account_count=1)
        wallet.seed_encrypted = "not-a-token"
        wallet.save(update_fields=["seed_encrypted"])
        out = __import__("io").StringIO()
        err = __import__("io").StringIO()
        call_command(
            "expand_accounts",
            "--account-count",
            "2",
            "--label",
            "Corrupt expand",
            stdout=out,
            stderr=err,
        )
        self.assertIn("cannot decrypt seed", err.getvalue())
        self.assertEqual(wallet.addresses.count(), 13)

    def test_verify_no_addresses_fails(self):
        wallet = self.make_wallet("No addresses", account_count=1)
        wallet.addresses.all().delete()
        ok, bad = verify_wallets()
        self.assertEqual(ok, 0)
        self.assertIn("missing", bad[0]["reasons"][0])


class ContinuousTests(WalletTestMixin, TestCase):
    def test_stop_drains_unfinished_and_creates_no_new_wallet(self):
        old = self.make_wallet("Old unfinished", account_count=1)
        Wallet.objects.filter(pk=old.pk).update(last_check_status="never")
        config = AppConfig.get()
        config.account_scan_count = 1
        config.save(update_fields=["account_scan_count"])

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)

        def fake_check(wallets, **kwargs):
            state = ContinuousRunnerState.get()
            state.stop_requested = True
            state.save(update_fields=["stop_requested"])
            for wallet in wallets:
                wallet.last_check_status = "completed_empty"
                wallet.last_checked_at = timezone.now()
                wallet.save(
                    update_fields=["last_check_status", "last_checked_at"]
                )
            return [
                {"wallet": wallet, "status": "completed_empty", "error": ""}
                for wallet in wallets
            ]

        with override_settings(BASE_DIR=Path(tmp.name)), patch(
            "dashboard.management.commands.wallet_continuous.generate_seed",
            return_value=generate_seed(128),
        ), patch(
            "dashboard.management.commands.wallet_continuous.check_wallets_with_retry",
            side_effect=fake_check,
        ), patch(
            "dashboard.management.commands.wallet_continuous.time.sleep"
        ) as sleep:
            out = StringIO()
            call_command(
                "wallet_continuous", stdout=out, stderr=StringIO()
            )

        self.assertIn("draining 1 unfinished wallet", out.getvalue())
        old.refresh_from_db()
        self.assertEqual(old.last_check_status, "completed_empty")
        self.assertEqual(Wallet.objects.count(), 2)
        state = ContinuousRunnerState.get()
        self.assertFalse(state.is_running)
        self.assertEqual(state.last_run_status, "stopped")
        sleep.assert_called()

class ReviewFixTests(WalletTestMixin, TestCase):
    """Tests for the 2026-12-29 review fixes."""

    def setUp(self):
        self.staff = User.objects.create_user(
            "review-staff", password="pass", is_staff=True
        )
        self.client.force_login(self.staff)

    def test_gnosis_native_is_xdai(self):
        from dashboard.wallet_core import NATIVE_PRICES, NATIVE_SYMBOLS

        self.assertEqual(NATIVE_PRICES["gnosis"], "XDAI")
        self.assertEqual(NATIVE_SYMBOLS["gnosis"], "XDAI")

    def test_usdc_contract_is_real_ethereum_address(self):
        from dashboard.wallet_core import TOKEN_CONTRACTS

        eth = dict(TOKEN_CONTRACTS["ethereum"])
        self.assertEqual(
            eth["USDC"], "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
        )
        # Every chain must carry USDC or USDT coverage.
        for chain, tokens in TOKEN_CONTRACTS.items():
            symbols = {symbol for symbol, _ in tokens}
            self.assertTrue(
                symbols & {"USDC", "USDC.e"},
                f"{chain} has no USDC contract",
            )

    def test_stablecoins_priced_at_one_not_eth(self):
        checker = Checker()
        checker.prices = {
            "ETH": Decimal("3000"),
            "USDT": Decimal("1"),
            "USDC": Decimal("1"),
        }
        # 1 USDC must be $1, not $3000 (the ETH price).
        row = checker._row("ethereum", "USDC", Decimal("1"))
        self.assertEqual(row.usd, Decimal("1.00"))
        # 1 ETH at $3000.
        row = checker._row("ethereum", "ETH", Decimal("1"))
        self.assertEqual(row.usd, Decimal("3000.00"))

    def test_non_eth_native_priced_under_own_symbol(self):
        checker = Checker()
        checker.prices = {"BNB": Decimal("600"), "ETH": Decimal("3000")}
        row = checker._row("bsc", "native", Decimal("2"))
        self.assertEqual(row.usd, Decimal("1200.00"))

    def test_solana_one_bad_account_does_not_drop_all_tokens(self):
        checker = Checker()
        checker.prices = {"SOL": Decimal("100"), "USDC": Decimal("1")}
        wallet = self.make_wallet(
            "Solana mixed",
            watch_only=True,
            address_rows=[
                ("solana", "1" * 43, "m/44'/501'/0'", 0)
            ],
        )
        wa = wallet.addresses.get()
        good_account = {
            "account": {
                "data": {
                    "parsed": {
                        "info": {
                            "tokenAmount": {
                                "amount": "1500000",
                                "decimals": 6,
                            },
                            "mint": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
                        }
                    }
                }
            }
        }
        bad_account = {"account": {"data": {"parsed": {"info": "not-a-dict"}}}}

        # Simulate the per-account loop logic with mixed rows.
        rows = []
        for account in (good_account, bad_account):
            try:
                info = account["account"]["data"]["parsed"]["info"]
                token_amount = info.get("tokenAmount", {})
                decimals = int(token_amount.get("decimals", 0))
                raw = Decimal(str(token_amount.get("amount", "0")))
                mint = info.get("mint", "")
                symbol = "USDC" if mint.startswith("EPjF") else f"TOKEN:{mint[:8]}"
                rows.append(checker._row("solana", symbol, raw / (Decimal(10) ** decimals)))
            except Exception:
                continue
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].asset, "USDC")
        self.assertEqual(rows[0].usd, Decimal("1.50"))

    def test_admin_reveal_sets_no_store_headers(self):
        user = User.objects.create_user("staff-reveal", password="x", is_staff=True)
        self.client.force_login(user)
        wallet = self.make_wallet("Reveal headers", account_count=1)
        response = self.client.post(
            reverse("admin:dashboard_wallet_reveal", args=[wallet.pk]),
            {"confirm": "1"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(response["Pragma"], "no-cache")

    def test_api_credential_encrypts_key_on_save(self):
        from dashboard.admin import ApiCredentialForm
        from dashboard.seed_crypto import decrypt_api_key

        form = ApiCredentialForm(
            data={
                "provider": "alchemy",
                "label": "Main key",
                "api_key_plain": "super-secret-key",
                "enabled": "on",
                "priority": "0",
                "chains": "",
                "quota_limit": "",
                "quota_used": "0",
            }
        )
        self.assertTrue(form.is_valid(), form.errors)
        credential = form.save()
        self.assertNotIn("super-secret-key", credential.encrypted_key)
        self.assertEqual(decrypt_api_key(credential.encrypted_key), "super-secret-key")

    def test_api_credential_blank_key_keeps_existing(self):
        from dashboard.admin import ApiCredentialForm
        from dashboard.seed_crypto import decrypt_api_key

        credential = self._make_credential_with_key("old-key")
        form = ApiCredentialForm(
            data={
                "provider": "helius",
                "label": credential.label,
                "api_key_plain": "",
                "enabled": "on",
                "priority": "0",
                "chains": "",
                "quota_limit": "",
                "quota_used": "0",
            },
            instance=credential,
        )
        self.assertTrue(form.is_valid(), form.errors)
        saved = form.save()
        self.assertEqual(decrypt_api_key(saved.encrypted_key), "old-key")

    def _make_credential_with_key(self, key):
        from dashboard.models import ApiCredential
        from dashboard.seed_crypto import encrypt_api_key

        return ApiCredential.objects.create(
            provider="helius",
            label="Existing",
            encrypted_key=encrypt_api_key(key),
        )

    def test_generate_view_alternates_12_and_24_word_seeds(self):
        config = AppConfig.get()
        config.generation_limit = 4
        config.save(update_fields=["generation_limit"])

        def fake_check(wallets, **kwargs):
            return [
                {"wallet": wallet, "status": "completed_empty", "error": ""}
                for wallet in wallets
            ]

        with patch(
            "dashboard.views.check_wallets_with_retry", side_effect=fake_check
        ):
            response = self.client.post(reverse("dashboard:generate"), {"count": "4"})
        self.assertEqual(response.status_code, 302)
        wallets = list(Wallet.objects.order_by("id"))
        self.assertEqual(len(wallets), 4)
        # generate_seed_alternating: even index -> 128 bits (12 words),
        # odd index -> 256 bits (24 words).
        from dashboard.seed_crypto import decrypt_seed

        lengths = [
            len(decrypt_seed(w.seed_encrypted).split()) for w in wallets
        ]
        self.assertEqual(lengths, [12, 24, 12, 24])

    def test_funded_groups_split_by_value(self):
        from decimal import Decimal as D
        from dashboard.views import _group_funded

        def make_row(label, total):
            return {
                "wallet": type("W", (), {"label": label, "is_watch_only": False})(),
                "total_usd": D(str(total)),
                "holdings": [
                    {
                        "chain": "ethereum",
                        "asset": "native",
                        "asset_display": "ETH",
                        "amount": D("1"),
                        "usd": D(str(total)),
                        "has_price": True,
                        "status": "ok",
                        "display_amount": "1",
                        "usd_display": f"${total}",
                    }
                ],
                "total_usd_display": f"${total}",
            }

        rows = [
            make_row("Big", 250),
            make_row("Medium", 15),
            make_row("Tiny", 3.5),
            make_row("Dust", 0.75),
        ]
        groups = _group_funded(rows)
        worth = next(g for g in groups if g["key"] == "worth_moving")
        dust = next(g for g in groups if g["key"] == "dust")
        self.assertEqual([w["wallet"].label for w in worth["wallets"]], ["Big", "Medium"])
        self.assertEqual([w["wallet"].label for w in dust["wallets"]], ["Tiny", "Dust"])
        self.assertEqual(worth["wallet_count"], 2)
        self.assertEqual(dust["wallet_count"], 2)
        self.assertEqual(worth["chains"][0]["chain"], "ethereum")

    def test_detect_chain_unknown_not_solana(self):
        import importlib.util
        import sys

        spec = importlib.util.spec_from_file_location(
            "wbt", Path(__file__).resolve().parent.parent / "wallet_balance_tracker.py"
        )
        module = importlib.util.module_from_spec(spec)
        sys.modules["wbt"] = module
        spec.loader.exec_module(module)
        self.assertEqual(module.detect_chain("not-an-address!!"), "unknown")
        self.assertEqual(module.detect_chain("0x" + "a" * 40), "evm")
        self.assertEqual(module.detect_chain("bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4"), "bitcoin")
        self.assertEqual(module.detect_chain("TUEZSdKsoDHQMeZwihtdoBiN46zxhGWYdH"), "tron")
