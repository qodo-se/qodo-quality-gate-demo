"""Application configuration proxy."""
import os


class Config:
    @property
    def invoice_export_page_size(self) -> int:
        try:
            value = int(os.environ.get("INVOICE_EXPORT_PAGE_SIZE", "500"))
        except ValueError:
            return 500
        return value if value > 0 else 500

    @property
    def invoice_export_key(self) -> str:
        key = os.environ.get("INVOICE_EXPORT_KEY")
        if not key:
            raise RuntimeError("INVOICE_EXPORT_KEY must be configured")
        return key
