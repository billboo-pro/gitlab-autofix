import logging
import re

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def redact(text: str, secrets: tuple[str, ...] = ()) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[redacted]")
    text = re.sub(r"\bglpat-[A-Za-z0-9_-]+", "[redacted]", text)
    text = re.sub(r"\bsk-[A-Za-z0-9_-]{12,}", "[redacted]", text)
    return text


class SecretStream:
    """Keep enough trailing text to redact known credentials split across pipe reads."""

    def __init__(self, secrets: tuple[str, ...]):
        self.secrets = tuple(sorted((x for x in secrets if x), key=len, reverse=True))
        self.keep = max((len(x) for x in self.secrets), default=1)
        self.pending = ""

    def feed(self, text: str, *, final: bool = False) -> str:
        self.pending += text
        for secret in self.secrets:
            self.pending = self.pending.replace(secret, "[redacted]")
        cut = len(self.pending) if final else max(0, len(self.pending) - self.keep)
        output, self.pending = self.pending[:cut], self.pending[cut:]
        return redact(output, self.secrets)


def summary_text(text: str, limit: int = 500, secrets: tuple[str, ...] = ()) -> str:
    text = redact(ANSI.sub("", text), secrets)
    text = re.sub(r"```.*?(?:```|$)", "[code omitted]", text, flags=re.DOTALL)
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", text)
    text = " ".join(text.replace("`", "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


class RedactingFormatter(logging.Formatter):
    def __init__(self, secrets: tuple[str, ...]):
        super().__init__("%(asctime)s %(levelname)s %(threadName)s %(message)s")
        self.secrets = secrets

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record), self.secrets)


def configure_logging(secrets: tuple[str, ...] = ()) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(RedactingFormatter(secrets))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
