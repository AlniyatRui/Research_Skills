#!/usr/bin/env python3
"""Download the official PDF for an arXiv identifier or URL."""

import argparse
import os
import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit
from urllib.request import Request, urlopen


ARXIV_ID = re.compile(r"(?:\d{4}\.\d{4,5}|[a-z][a-z.\-]*/\d{7})(?:v[1-9]\d*)?", re.I | re.ASCII)
ARXIV_HOSTS = {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}


def arxiv_id(value):
    value = value.strip()
    url = urlsplit(value)
    if url.scheme in {"http", "https"}:
        path = unquote(url.path).strip("/")
        if url.hostname in ARXIV_HOSTS:
            kind, _, value = path.partition("/")
            if kind not in {"abs", "pdf", "html", "src", "e-print"}:
                raise ValueError("Expected an arXiv article, PDF, or source URL")
        elif url.hostname == "doi.org" and path.lower().startswith("10.48550/arxiv."):
            value = path[len("10.48550/arxiv."):]
        else:
            raise ValueError("Expected an arXiv URL or arXiv DOI")
    for prefix in ("arxiv:", "10.48550/arxiv."):
        if value.lower().startswith(prefix):
            value = value[len(prefix):].strip()
    value = re.sub(r"\.pdf$", "", value, flags=re.I)
    if not ARXIV_ID.fullmatch(value):
        raise ValueError(f"Invalid arXiv identifier: {value!r}")
    return re.sub(r"V(?=\d+$)", "v", value)


def download(identifier, output):
    url = f"https://arxiv.org/pdf/{identifier}"
    if output.exists():
        raise FileExistsError(output)
    request = Request(url, headers={"User-Agent": "ResearchSkills/1.0 (arXiv PDF download)"})
    with TemporaryDirectory(dir=output.parent) as directory:
        staged = Path(directory) / "original.pdf"
        with urlopen(request, timeout=60) as response, staged.open("wb") as handle:
            header = response.read(1024)
            if not header.startswith(b"%PDF-"):
                raise ValueError(f"arXiv did not return a PDF: {response.geturl()}")
            handle.write(header)
            shutil.copyfileobj(response, handle)
            length = response.headers.get("Content-Length")
            if length and handle.tell() != int(length):
                raise ValueError("The PDF download is incomplete")
        os.link(staged, output)
    return url


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("identifier", help="arXiv ID, URL, or arXiv DOI")
    parser.add_argument("output", type=Path, help="new path for the original PDF")
    args = parser.parse_args()
    try:
        print(download(arxiv_id(args.identifier), args.output))
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
