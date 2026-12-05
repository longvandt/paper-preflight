"""Build examples/leaky-paper.pdf, a made-up 11-page submission with typical anonymity mistakes.

    pip install reportlab
    python examples/make_demo.py
    blindlint check examples/leaky-paper.pdf --venue iclr

All names, links and grant numbers are fictional.
"""

from pathlib import Path

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

OUT = Path(__file__).with_name("leaky-paper.pdf")
FILLER = "We evaluate sparse attention on long-context benchmarks and report accuracy and memory use."


def main() -> None:
    c = canvas.Canvas(str(OUT), pagesize=letter)
    c.setAuthor("Jane Doe")  # what hyperref's pdfusetitle does with \author
    c.setTitle("Sparse Attention at Scale")

    def page(lines, links=()):
        y = 740
        for line in lines:
            c.drawString(72, y, line)
            y -= 14
        for uri in links:
            c.linkURL(uri, (72, 90, 160, 102))
        c.showPage()

    page(
        [
            "Under review as a conference paper at ICLR 2027",
            "Sparse Attention at Scale",
            "Jane Doe, John Roe",
            "Example State University",
            "Abstract",
            "We extend our previous work [7] on block-sparse attention to million-token contexts.",
            "Code is available at https://github.com/janedoe-lab/sparse-scale.",
            "Correspondence: jane.doe@cs.example-state.edu",
        ]
        + [FILLER] * 34,
        links=["https://github.com/janedoe-lab/sparse-scale"],
    )
    for _ in range(8):
        page(["Under review as a conference paper at ICLR 2027"] + [FILLER] * 42)
    page(
        ["Under review as a conference paper at ICLR 2027"]
        + [FILLER] * 20
        + [
            "Full logs: https://www.dropbox.com/s/x81k/logs.zip. Experiments ran on the Example State University cluster.",
            "Acknowledgments",
            "This work was supported by the National Science Foundation under grant No. IIS-2291034.",
            "References",
            "[7] J. Doe and J. Roe. Block-sparse attention. 2025.",
        ]
    )
    page(["Under review as a conference paper at ICLR 2027", "[8] More references."])
    c.save()
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
