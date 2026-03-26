import logging
import logging.handlers
import os
from pathlib import Path


def setup_logging(log_dir: str, level: str = "INFO") -> None:
    """Configure logging for the orchestrator.

    Sets up:
    - Console handler (StreamHandler) at INFO level with human-readable format
    - File handler (RotatingFileHandler) at DEBUG level with detailed format
      - File: {log_dir}/orchestrator.log
      - Max size: 10MB per file
      - Keep 5 backup files

    Log format:
    - Console: "%(asctime)s [%(levelname)s] %(message)s"
    - File: "%(asctime)s [%(levelname)s] %(name)s:%(lineno)d - %(message)s"

    Date format: "%Y-%m-%d %H:%M:%S"
    """
    # Ensure log directory exists
    os.makedirs(log_dir, exist_ok=True)

    log_file = os.path.join(log_dir, "orchestrator.log")

    # Root logger configuration
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.DEBUG)

    # Clear any existing handlers (in case of reload)
    root_logger.handlers.clear()

    # Date format
    datefmt = "%Y-%m-%d %H:%M:%S"

    # Console handler - INFO level, concise format
    console_handler = logging.StreamHandler()
    console_handler.setLevel(getattr(logging, level.upper(), logging.INFO))
    console_format = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt=datefmt)
    console_handler.setFormatter(console_format)
    root_logger.addHandler(console_handler)

    # File handler - DEBUG level, detailed format, rotating
    file_handler = logging.handlers.RotatingFileHandler(
        log_file,
        maxBytes=10 * 1024 * 1024,  # 10 MB
        backupCount=5,
        encoding="utf-8"
    )
    file_handler.setLevel(logging.DEBUG)
    file_format = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s:%(lineno)d - %(message)s",
        datefmt=datefmt
    )
    file_handler.setFormatter(file_format)
    root_logger.addHandler(file_handler)

    # Suppress noisy loggers
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("requests").setLevel(logging.WARNING)

    logging.info("Logging initialized. File: %s", log_file)
