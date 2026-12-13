"""Publisher PDF address patterns, used only with --try-publisher-urls (off by default).

Kept in their own module: they are data, not route logic. Each guessed address is still checked against
the link-out list and robots.txt before it is fetched (af_sources.publisher)."""

PDF_URL_PATTERNS = (
    "https://journals.sagepub.com/doi/pdf/{doi}",
    "https://onlinelibrary.wiley.com/doi/pdf/{doi}",
    "https://www.tandfonline.com/doi/pdf/{doi}",
    "https://royalsocietypublishing.org/doi/pdf/{doi}",
    "https://link.springer.com/content/pdf/{doi}.pdf",
)
