"""`pith` for the browser journeys, with stand-ins for Telegram and the mail server. The dashboard
cannot point either channel elsewhere, so the stand-ins are set up around the real program."""
import imaplib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))

# pylint: disable=wrong-import-position,import-error  # tests/ joins the path above
from stubs.fake_imap import FakeMail
from stubs.fake_telegram import FakeTelegram

from pith import cli


def main(argv: list[str]) -> int:
    """Run `pith` with `argv`, which must name a throwaway --home."""
    config = Path(argv[argv.index("--home") + 1]) / "config.toml"
    imaplib.IMAP4_SSL = FakeMail
    with FakeTelegram() as telegram:
        with config.open("a", encoding="utf-8") as f:
            f.write(f'\n[channels.telegram]\napi_base = "{telegram.url}"\n')
        return cli.main(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
