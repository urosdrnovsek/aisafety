"""Exceptions raised inside unseen. scan_file() turns all of them into result.errors."""


class UnseenError(Exception):
    """Base class for every error unseen raises on purpose."""


class UnsupportedFormat(UnseenError):
    """The file is not a format unseen can read."""


class UnsafeDocument(UnseenError):
    """The file was refused because reading it could harm the machine (zip bomb, DTD, ...)."""


class ParseError(UnseenError):
    """The file claims a supported format but its contents are broken."""
