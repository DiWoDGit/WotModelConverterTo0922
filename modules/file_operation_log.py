# -*- coding: utf-8 -*-
"""Small, dependency-free logging helpers for converter and merge file operations."""
from __future__ import annotations

import hashlib
import logging
import shutil
import sys
from pathlib import Path


def configure_file_logger(path: Path, name: str) -> logging.Logger:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(name)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    handler = logging.FileHandler(str(path), mode="w", encoding="utf-8")
    handler.setFormatter(logging.Formatter(
        "%(asctime)s.%(msecs)03d %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))
    logger.addHandler(handler)
    logger.info("LOG_OPEN path=%s", path)
    return logger


def close_file_logger(logger: logging.Logger) -> None:
    """Flush and close every handler owned by this logger."""
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.flush()
        finally:
            handler.close()


class _ConsoleTee:
    def __init__(self, stream, logger: logging.Logger, level: int):
        self._stream = stream
        self._logger = logger
        self._level = level

    def write(self, value):
        result = self._stream.write(value)
        for line in value.splitlines():
            if line.strip():
                self._logger.log(self._level, "CONSOLE %s", line.rstrip())
        return len(value) if result is None else result

    def flush(self):
        self._stream.flush()
        for handler in self._logger.handlers:
            handler.flush()

    def __getattr__(self, name):
        return getattr(self._stream, name)


def install_console_tee(logger: logging.Logger):
    old_stdout, old_stderr = sys.stdout, sys.stderr
    sys.stdout = _ConsoleTee(old_stdout, logger, logging.INFO)
    sys.stderr = _ConsoleTee(old_stderr, logger, logging.ERROR)

    def restore():
        sys.stdout = old_stdout
        sys.stderr = old_stderr

    return restore


def install_path_audit(logger: logging.Logger, roots):
    """Log writes, replacements, copies and deletes within the given roots."""
    scoped_roots = [Path(root).resolve() for root in roots]
    original_write_bytes = Path.write_bytes
    original_write_text = Path.write_text
    original_replace = Path.replace
    original_unlink = Path.unlink
    original_copy2 = shutil.copy2
    original_rmtree = shutil.rmtree

    def in_scope(value) -> bool:
        try:
            candidate = Path(value).resolve()
            return any(candidate == root or root in candidate.parents for root in scoped_roots)
        except (OSError, RuntimeError, TypeError, ValueError):
            return False

    def snapshot(path):
        path = Path(path)
        try:
            if not path.is_file():
                return None
            payload = path.read_bytes()
            return {
                "size": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
        except OSError:
            return None

    def action_for(previous):
        return "overwrite" if previous is not None else "create"

    def audited_write_bytes(self, data):
        path = Path(self)
        tracked = in_scope(path)
        previous = snapshot(path) if tracked else None
        try:
            result = original_write_bytes(self, data)
        except Exception:
            if tracked:
                logger.exception("FILE_WRITE_FAILED path=%s", path)
            raise
        if tracked:
            payload = bytes(data)
            logger.info(
                "FILE_WRITE action=%s path=%s previous_bytes=%s bytes=%d sha256=%s",
                action_for(previous), path,
                previous["size"] if previous else 0,
                len(payload), hashlib.sha256(payload).hexdigest(),
            )
        return result

    def audited_write_text(self, data, *args, **kwargs):
        path = Path(self)
        tracked = in_scope(path)
        previous = snapshot(path) if tracked else None
        try:
            result = original_write_text(self, data, *args, **kwargs)
        except Exception:
            if tracked:
                logger.exception("FILE_WRITE_TEXT_FAILED path=%s", path)
            raise
        if tracked:
            current = snapshot(path) or {}
            logger.info(
                "FILE_WRITE_TEXT action=%s path=%s previous_bytes=%s bytes=%s sha256=%s",
                action_for(previous), path,
                previous["size"] if previous else 0,
                current.get("size", 0), current.get("sha256", ""),
            )
        return result

    def audited_replace(self, target):
        source = Path(self)
        destination = Path(target)
        tracked = in_scope(source) or in_scope(destination)
        previous_target = snapshot(destination) if tracked else None
        source_info = snapshot(source) if tracked else None
        try:
            result = original_replace(self, target)
        except Exception:
            if tracked:
                logger.exception("FILE_REPLACE_FAILED source=%s target=%s", source, destination)
            raise
        if tracked:
            current = snapshot(destination) or {}
            logger.info(
                "FILE_REPLACE action=%s source=%s target=%s source_bytes=%s previous_target_bytes=%s bytes=%s sha256=%s",
                action_for(previous_target), source, destination,
                source_info["size"] if source_info else 0,
                previous_target["size"] if previous_target else 0,
                current.get("size", 0), current.get("sha256", ""),
            )
        return result

    def audited_unlink(self, *args, **kwargs):
        path = Path(self)
        tracked = in_scope(path)
        previous = snapshot(path) if tracked else None
        result = original_unlink(self, *args, **kwargs)
        if tracked:
            logger.info(
                "FILE_DELETE path=%s previous_bytes=%s previous_sha256=%s",
                path, previous["size"] if previous else 0,
                previous["sha256"] if previous else "",
            )
        return result

    def audited_copy2(src, dst, *args, **kwargs):
        destination = Path(dst)
        tracked = in_scope(destination)
        previous = snapshot(destination) if tracked else None
        try:
            result = original_copy2(src, dst, *args, **kwargs)
        except Exception:
            if tracked:
                logger.exception("FILE_COPY_FAILED source=%s target=%s", src, dst)
            raise
        if tracked:
            current = snapshot(destination) or {}
            logger.info(
                "FILE_COPY action=%s source=%s target=%s previous_bytes=%s bytes=%s sha256=%s",
                action_for(previous), src, destination,
                previous["size"] if previous else 0,
                current.get("size", 0), current.get("sha256", ""),
            )
        return result

    def audited_rmtree(path, *args, **kwargs):
        tracked = in_scope(path)
        if tracked:
            logger.info("DIRECTORY_REMOVE path=%s", path)
        try:
            return original_rmtree(path, *args, **kwargs)
        except Exception:
            if tracked:
                logger.exception("DIRECTORY_REMOVE_FAILED path=%s", path)
            raise

    Path.write_bytes = audited_write_bytes
    Path.write_text = audited_write_text
    Path.replace = audited_replace
    Path.unlink = audited_unlink
    shutil.copy2 = audited_copy2
    shutil.rmtree = audited_rmtree

    def restore():
        Path.write_bytes = original_write_bytes
        Path.write_text = original_write_text
        Path.replace = original_replace
        Path.unlink = original_unlink
        shutil.copy2 = original_copy2
        shutil.rmtree = original_rmtree

    return restore
