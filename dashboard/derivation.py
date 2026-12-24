from dataclasses import dataclass

from bip_utils import (
    Bip39SeedGenerator,
    Bip44,
    Bip44Changes,
    Bip44Coins,
    Bip49,
    Bip49Coins,
    Bip84,
    Bip84Coins,
    Bip86,
    Bip86Coins,
)


@dataclass(frozen=True)
class DerivedAddress:
    chain: str
    address: str
    path: str
    account_index: int = 0


def derive_addresses(seed_phrase: str, account_count: int = 1):
    """
    Derive the addresses this project knows how to check.

    Solana has three common preset paths because wallets have not agreed on one:
      m/44'/501'/<account>'        Trust Wallet style
      m/44'/501'/<account>'/0'     Phantom, Solflare, Backpack
      m/44'/501'                   legacy root (account 0 only)

    account_count controls how many BIP44 account indexes are derived. The
    default of 1 preserves the old behaviour: account 0 only.
    """
    if account_count < 1:
        account_count = 1

    seed_bytes = Bip39SeedGenerator(seed_phrase).Generate()
    out = []

    for account_index in range(account_count):
        # EVM: one key per account, same address on every EVM chain.
        ctx = (
            Bip44.FromSeed(seed_bytes, Bip44Coins.ETHEREUM)
            .Purpose()
            .Coin()
            .Account(account_index)
            .Change(Bip44Changes.CHAIN_EXT)
            .AddressIndex(0)
        )
        out.append(
            DerivedAddress(
                "evm",
                ctx.PublicKey().ToAddress(),
                f"m/44'/60'/{account_index}'/0/0",
                account_index,
            )
        )

        # Bitcoin: four address types, receive and change, per account.
        bitcoin_variants = [
            (Bip84, Bip84Coins.BITCOIN, "m/84'/0'"),
            (Bip86, Bip86Coins.BITCOIN, "m/86'/0'"),
            (Bip49, Bip49Coins.BITCOIN, "m/49'/0'"),
            (Bip44, Bip44Coins.BITCOIN, "m/44'/0'"),
        ]
        for cls, coin, base_path in bitcoin_variants:
            for change, change_name in (
                (0, "0"),
                (1, "1"),
            ):
                ctx = (
                    cls.FromSeed(seed_bytes, coin)
                    .Purpose()
                    .Coin()
                    .Account(account_index)
                    .Change(
                        Bip44Changes.CHAIN_EXT
                        if change == 0
                        else Bip44Changes.CHAIN_INT
                    )
                    .AddressIndex(0)
                )
                out.append(
                    DerivedAddress(
                        "bitcoin",
                        ctx.PublicKey().ToAddress(),
                        f"{base_path}/{account_index}'/{change_name}/0",
                        account_index,
                    )
                )

        # TRON.
        ctx = (
            Bip44.FromSeed(seed_bytes, Bip44Coins.TRON)
            .Purpose()
            .Coin()
            .Account(account_index)
            .Change(Bip44Changes.CHAIN_EXT)
            .AddressIndex(0)
        )
        out.append(
            DerivedAddress(
                "tron",
                ctx.PublicKey().ToAddress(),
                f"m/44'/195'/{account_index}'/0/0",
                account_index,
            )
        )

        # Solana: the 4-level path is the Phantom/Solflare/Backpack one.
        base = (
            Bip44.FromSeed(seed_bytes, Bip44Coins.SOLANA)
            .Purpose()
            .Coin()
            .Account(account_index)
        )
        out.append(
            DerivedAddress(
                "solana",
                base.PublicKey().ToAddress(),
                f"m/44'/501'/{account_index}'",
                account_index,
            )
        )
        ch = base.Change(Bip44Changes.CHAIN_EXT)
        out.append(
            DerivedAddress(
                "solana",
                ch.PublicKey().ToAddress(),
                f"m/44'/501'/{account_index}'/0'",
                account_index,
            )
        )
        if account_index == 0:
            legacy = (
                Bip44.FromSeed(seed_bytes, Bip44Coins.SOLANA)
                .Purpose()
                .Coin()
            )
            out.append(
                DerivedAddress(
                    "solana",
                    legacy.PublicKey().ToAddress(),
                    "m/44'/501'",
                    0,
                )
            )

    return out