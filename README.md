# Legal Document Review

Local Windows application for:

- **Review:** analyse related DOCX files for references, consistency, spelling, grammar, and drafting issues; export interactive reports and highlighted copies.
- **Mapping:** map pasted legal concepts against one DOCX or text-based PDF.

Documents stay local and source files are not modified.

## Run

```powershell
python -m pip install -e ".[dev]"
legal-review-gui
```

## Build

```powershell
pyinstaller --noconfirm --clean legal-review.spec
```

The packaged Windows application is available from
[GitHub Releases](https://github.com/parshav-potato/legal-document-review/releases/latest).
