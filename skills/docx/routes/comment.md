# Route: Add Comments

> **Output rule — decide this before you modify anything.** Adding comments edits an existing
> document, so by default write to a NEW sibling file (`<stem>_updated.docx`) and never touch the
> input; overwrite in place ONLY if the user explicitly asks to edit their own file — then first copy
> it to `<stem>_backup.docx` next to it (never the system temp dir).

## Method: OOXML Direct Manipulation (Recommended — Reliable)

### Step 1: Unpack

```bash
IN="input.docx"; STEM="${IN%.docx}"     # deliverable will be "${STEM}_updated.docx"
mkdir work && cd work && unzip "../$IN"
```

### Step 2: Create/update word/comments.xml

```xml
<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:comments xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
            xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <w:comment w:id="1" w:author="Reviewer" w:date="2024-01-15T10:30:00Z" w:initials="R">
    <w:p>
      <w:r>
        <w:t>This section needs more detail.</w:t>
      </w:r>
    </w:p>
  </w:comment>
</w:comments>
```

### Step 3: Mark comment range in document.xml

```xml
<w:commentRangeStart w:id="1"/>
<w:r><w:t>Text being commented on</w:t></w:r>
<w:commentRangeEnd w:id="1"/>
<w:r>
  <w:rPr><w:rStyle w:val="CommentReference"/></w:rPr>
  <w:commentReference w:id="1"/>
</w:r>
```

### Step 4: Update relationships

In `word/_rels/document.xml.rels`, add:
```xml
<Relationship Id="rIdComments" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments" Target="comments.xml"/>
```

### Step 5: Update Content_Types

In `[Content_Types].xml`, ensure:
```xml
<Override PartName="/word/comments.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"/>
```

### Step 6: Pack

```bash
cd work && fc-python -c "
import os, zipfile
# Pack to a NEW sibling file - never to the user's original path
out = os.path.join('..', '${STEM}_updated.docx')
with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
    for r, ds, fs in os.walk('.'):
        ds[:] = sorted(d for d in ds if not d.startswith('.'))   # skip dotfiles/dirs
        for f in sorted(fs):
            if f.startswith('.'):
                continue
            p = os.path.join(r, f)
            z.write(p, os.path.relpath(p, '.').replace(os.sep, '/'))
"
```

## python-docx: Not the Route Here

`python-docx` itself is preinstalled, but its native comment support is limited and version-dependent, and `python-docx-ng` is **not** preinstalled — do not install it yourself. Adding a comment means creating `comments.xml` (plus `commentsExtended.xml` / `commentsIds.xml`, the relationship and the content-type entry), which is exactly what the steps above do by hand and what the preinstalled `Document` library does for you: `doc.add_comment(start, end, text)` (see `references/ooxml.md`).

## When to Use Each Method

| Scenario | Method |
|----------|--------|
| Add 1-2 simple comments | OOXML steps above |
| Batch review (many comments) | `Document.add_comment()` from `references/ooxml.md`, or the OOXML steps in a Python script |
| Comment on specific words | OOXML (precise range control) |
| Quick annotation | `Document.add_comment()` — python-docx's own comment support is not the route here |
