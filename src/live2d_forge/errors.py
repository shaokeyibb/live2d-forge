"""The one exception callers need to handle: what went wrong, a stable code, and what to do about it."""


class ForgeError(Exception):
    """`code` is stable and safe to branch on; `fix` is a command or an action that resolves the problem."""

    def __init__(self, message: str, code: str = "failed", fix: str | None = None) -> None:
        super().__init__(message)
        self.message, self.code, self.fix = message, code, fix

    def as_dict(self) -> dict:
        return {"code": self.code, "message": self.message, **({"fix": self.fix} if self.fix else {})}
