"""Exception hierarchy. Every OdooCiError message is shown to users and agents as-is."""


class OdooCiError(Exception):
    """Base class for expected, user-facing errors. `hint`: what the user can do about it."""

    def __init__(self, message: str = "", hint: str | None = None):
        super().__init__(message)
        self.hint = hint


class ConfigError(OdooCiError):
    pass


class ProjectError(OdooCiError):
    pass


class ScopeError(OdooCiError):
    pass


class SourceError(OdooCiError):
    pass


class GitError(OdooCiError):
    pass


class GitTimeout(GitError):
    pass


class TemplateError(OdooCiError):
    pass


class RunError(OdooCiError):
    pass


class RunCancelled(Exception):
    """Raised inside a run when its cancel event is set."""
