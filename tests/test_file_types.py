"""csv / json / ics / vcf / eml are read by code (no model); an email's body still goes to the model."""
import json

from pith.pipeline import runner
from pith.worker import Processed

CSV = b"name,price,qty\nwidget,9.50,3\ngadget,12.00,7\ngizmo,4.25,10\n"
ICS = (b"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nSUMMARY:Team sync\r\nDTSTART:20261123T090000\r\n"
       b"DTEND:20261123T093000\r\nLOCATION:Room 4\r\nEND:VEVENT\r\nBEGIN:VEVENT\r\nSUMMARY:Dentist\r\n"
       b"DTSTART:20261201\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
VCF = (b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Ada Lovelace\r\nORG:Analytical Engines\r\nTEL:+44 20 7946 0000\r\n"
       b"EMAIL:ada@example.com\r\nEND:VCARD\r\n")
EML = (b"From: Bob <bob@example.com>\r\nTo: me@example.com\r\nDate: Mon, 23 Nov 2026 10:00:00 +0000\r\n"
       b"Subject: Invoice 42\r\nContent-Type: text/plain\r\n\r\nPlease pay 120 EUR by 5 December 2026.\r\n")


def note_of(svc, data, name):
    iid = svc.inbox.submit(adapter="t", file=data, filename=name).id
    assert isinstance(runner.process(svc, iid), Processed)
    row = svc.conn.execute("SELECT * FROM knowledge_items WHERE kind='note'").fetchone()
    return svc.conn.execute("SELECT content_type FROM sources").fetchone()[0], row


def test_csv_becomes_a_data_note_without_a_model(svc):
    ct, row = note_of(svc, CSV, "stock.csv")
    assert ct == "data" and "- **Rows:** 3" in row["body"] and "- **Columns:** name, price, qty" in row["body"]
    assert json.loads(row["data_json"])["stats"]["calls"] == 0


def test_json_array_and_jsonl_count_rows(svc, tmp_path):
    ct, row = note_of(svc, json.dumps([{"a": 1}, {"a": 2}]).encode(), "x.json")
    assert ct == "data" and "- **Rows:** 2" in row["body"] and "json array" in row["body"]


def test_broken_json_asks_for_a_paste_instead_of_failing(svc):
    iid = svc.inbox.submit(adapter="t", file=b"{not json", filename="bad.json").id
    out = runner.process(svc, iid)
    assert type(out).__name__ == "NeedsClarification"


def test_calendar_lists_events_with_times_and_places(svc):
    ct, row = note_of(svc, ICS, "plan.ics")
    assert ct == "calendar"
    assert "**Team sync:** 2026-11-23 09:00 to 2026-11-23 09:30 · Room 4" in row["body"]
    assert "**Dentist:** 2026-12-01" in row["body"]


def test_vcard_becomes_a_contact_note(svc):
    ct, row = note_of(svc, VCF, "ada.vcf")
    assert ct == "contact" and "**Ada Lovelace:** Analytical Engines, +44 20 7946 0000, ada@example.com" in row["body"]


def test_email_headers_are_facts_and_body_is_stored(svc):
    iid = svc.inbox.submit(adapter="t", file=EML, filename="inv.eml").id
    assert isinstance(runner.process(svc, iid), Processed)
    src = svc.conn.execute("SELECT * FROM sources").fetchone()
    assert src["content_type"] == "email" and src["title"] == "Invoice 42" and "bob@example.com" in src["author"]
    text = "\n".join(r["text"] for r in svc.conn.execute("SELECT text FROM segments"))
    assert "Please pay 120 EUR" in text and "Subject: Invoice 42" in text


# ---- one submission, many items --------------------------------------------------------

import io  # noqa: E402
import zipfile  # noqa: E402


def zipped(**files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def test_pasted_list_of_links_becomes_one_item_each(svc):
    r = svc.inbox.submit(adapter="t", text="https://a.test/1\nhttps://a.test/2\n\nhttps://a.test/3",
                         external_id="m1")
    assert len(r.ids) == 3 and r.id == r.ids[0]
    assert svc.conn.execute("SELECT COUNT(*) FROM inbox_items").fetchone()[0] == 3
    again = svc.inbox.submit(adapter="t", text="https://a.test/1\nhttps://a.test/2\nhttps://a.test/3",
                             external_id="m1")
    assert again.ids == r.ids  # replay with the same external id is a no-op, not 3 more rows


def test_text_with_prose_or_one_link_is_not_split(svc):
    assert svc.inbox.submit(adapter="t", text="read this\nhttps://a.test/1\nhttps://a.test/2").ids == ()
    assert svc.inbox.submit(adapter="t", text="https://a.test/only").ids == ()
    r = svc.inbox.submit(adapter="t", text="https://a.test/x\nhttps://a.test/y", as_note=True)
    assert r.ids == ()  # as_note keeps the text verbatim


def test_bookmarks_export_and_url_file_are_split(svc):
    html = (b"<!DOCTYPE NETSCAPE-Bookmark-file-1><DL><DT><A HREF=\"https://b.test/1?a=1&amp;b=2\">x</A>"
            b"<DT><A HREF=\"https://b.test/2\">y</A><DT><A HREF=\"mailto:z@z\">z</A></DL>")
    r = svc.inbox.submit(adapter="t", file=html, filename="bookmarks.html")
    urls = [svc.inbox.get(i)["canonical_url"] for i in r.ids]
    assert len(urls) == 2 and any("a=1&b=2" in u for u in urls)
    one = svc.inbox.submit(adapter="t", file=b"[InternetShortcut]\nURL=https://c.test/p\n", filename="p.url")
    assert svc.inbox.get(one.id)["kind_hint"] == "url"


def test_zip_becomes_one_item_per_file_and_skips_junk(svc):
    data = zipped(**{"a.txt": "alpha note", "sub/b.csv": "x,y\n1,2\n", "__MACOSX/._a.txt": "junk",
                     ".hidden": "h"})
    r = svc.inbox.submit(adapter="t", file=data, filename="pack.zip")
    names = sorted(svc.inbox.get(i)["original_filename"] for i in r.ids)
    assert names == ["a.txt", "b.csv"]
    assert "from pack.zip" in svc.inbox.get(r.ids[0])["user_context"]


def test_zip_over_the_cap_or_with_dropped_files_stays_one_stored_item(svc, monkeypatch):
    from pith.inbox import links
    monkeypatch.setattr(links, "MAX_ZIP_MEMBERS", 2)
    big = svc.inbox.submit(adapter="t", file=zipped(**{"a.txt": "a", "b.txt": "b", "c.txt": "c"}),
                           filename="big.zip")
    assert big.ids == () and svc.inbox.get(big.id)["original_filename"] == "big.zip"
    nested = svc.inbox.submit(adapter="t", file=zipped(**{"a.txt": "a", "in.zip": "PK"}), filename="n.zip")
    assert nested.ids == ()
    bad = svc.inbox.submit(adapter="t", file=b"not a zip", filename="q.zip")
    assert bad.ids == ()


def test_zip_member_paths_never_leave_the_archive(svc):
    r = svc.inbox.submit(adapter="t", file=zipped(**{"../../evil.txt": "e", "b.txt": "b"}), filename="z.zip")
    assert sorted(svc.inbox.get(i)["original_filename"] for i in r.ids) == ["b.txt", "evil.txt"]


def test_epub_chapters_follow_the_spine(svc):
    def ch(t):
        return f"<html><body><h1>{t}</h1><p>{t} text. ".encode() + b"Words here. " * 30 + b"</p></body></html>"
    opf = (b'<package xmlns="http://www.idpf.org/2007/opf"><manifest><item id="a" href="a.xhtml"/>'
           b'<item id="b" href="b.xhtml"/></manifest><spine><itemref idref="b"/><itemref idref="a"/></spine></package>')
    cont = (b'<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
            b'<rootfile full-path="OEBPS/content.opf"/></rootfiles></container>')
    data = zipped(**{"META-INF/container.xml": cont, "OEBPS/content.opf": opf,
                     "OEBPS/a.xhtml": ch("Alpha"), "OEBPS/b.xhtml": ch("Bravo")})
    iid = svc.inbox.submit(adapter="t", file=data, filename="book.epub").id
    assert isinstance(runner.process(svc, iid), Processed)
    rows = svc.conn.execute("SELECT locator, text FROM segments ORDER BY id").fetchall()
    assert rows[0]["locator"].startswith("chapter=1") and "Bravo" in rows[0]["text"]
    assert any("Alpha" in r["text"] for r in rows)


def _xlsx(sheet_xml, shared=("Name", "Qty", "Note", "Widget", "note x")):
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rel = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    si = "".join(f"<si><t>{t}</t></si>" for t in shared)
    return zipped(**{
        "xl/workbook.xml": f'<workbook {ns} {rel}><sheets><sheet name="Stock" sheetId="1" r:id="rId9"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId9" Target="worksheets/sheet1.xml"/></Relationships>',
        "xl/sharedStrings.xml": f"<sst {ns}>{si}</sst>",
        "xl/worksheets/sheet1.xml": f"<worksheet {ns}><sheetData>{sheet_xml}</sheetData></worksheet>"})


def test_xlsx_gaps_keep_values_under_their_own_column_and_sheet_is_named(svc):
    rows = ('<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="C1" t="s"><v>2</v></c></row>'
            '<row r="2"><c r="A2" t="s"><v>3</v></c><c r="C2" t="s"><v>4</v></c></row>')  # B2 is empty and omitted
    iid = svc.inbox.submit(adapter="t", file=_xlsx(rows), filename="s.xlsx").id
    assert isinstance(runner.process(svc, iid), Processed)
    text = svc.conn.execute("SELECT text FROM segments").fetchone()[0]
    assert text.startswith("Sheet: Stock") and "Widget\t\tnote x" in text  # note x stays in column C


def test_pptx_slides_follow_the_deck_order(svc):
    a = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
    slide = lambda t: f'<sld {a}><a:p><a:r><a:t>{t}</a:t></a:r></a:p></sld>'  # noqa: E731
    pres = ('<presentation xmlns="http://schemas.openxmlformats.org/presentationml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sldIdLst>'
            '<sldId id="1" r:id="r2"/><sldId id="2" r:id="r1"/></sldIdLst></presentation>')
    rels = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="r1" Target="slides/slide1.xml"/><Relationship Id="r2" Target="slides/slide2.xml"/></Relationships>')
    data = zipped(**{"ppt/presentation.xml": pres, "ppt/_rels/presentation.xml.rels": rels,
                     "ppt/slides/slide1.xml": slide("Second in deck"), "ppt/slides/slide2.xml": slide("First in deck")})
    iid = svc.inbox.submit(adapter="t", file=data, filename="d.pptx").id
    assert isinstance(runner.process(svc, iid), Processed)
    text = "\n".join(r[0] for r in svc.conn.execute("SELECT text FROM segments ORDER BY id"))
    assert text.index("First in deck") < text.index("Second in deck")


def test_recurring_event_says_how_often(svc):
    ics = (b"BEGIN:VEVENT\r\nSUMMARY:Standup\r\nDTSTART:20261123T090000\r\n"
           b"RRULE:FREQ=WEEKLY;BYDAY=MO,WE;COUNT=10\r\nEND:VEVENT\r\n")
    ct, row = note_of(svc, b"BEGIN:VCALENDAR\r\n" + ics + b"END:VCALENDAR\r\n", "r.ics")
    assert "repeats weekly on MO, WE, 10 times" in row["body"]


def _eml_with(*atts):
    from email.message import EmailMessage
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = "bob@example.com", "me@example.com", "Contract"
    m.set_content("See attached.")
    for name, data, mt in atts:
        m.add_attachment(data, maintype=mt[0], subtype=mt[1], filename=name)
    return m.as_bytes()


def test_email_attachments_become_their_own_items_once(svc):
    eml = _eml_with(("notes.txt", b"attached text " * 10, ("text", "plain")),
                    ("logo.png", b"\x89PNG tiny", ("image", "png")),
                    ("smime.p7s", b"sig", ("application", "pkcs7-signature")))
    r = svc.inbox.submit(adapter="t", file=eml, filename="m.eml", external_id="e1")
    rows = svc.conn.execute("SELECT original_filename, user_context FROM inbox_items ORDER BY submitted_at").fetchall()
    assert [x["original_filename"] for x in rows] == ["m.eml", "notes.txt"]
    assert rows[1]["user_context"] == 'attachment of "Contract"'
    svc.inbox.submit(adapter="t", file=eml, filename="m.eml", external_id="e1")  # replay: nothing new
    again = svc.inbox.submit(adapter="t", file=eml, filename="again.eml")  # same bytes, other id: duplicate
    assert again.duplicate_of == r.id
    assert svc.conn.execute("SELECT COUNT(*) FROM inbox_items").fetchone()[0] == 2
    assert svc.conn.execute("SELECT user_context FROM inbox_items WHERE original_filename='notes.txt'").fetchone()[0] == 'attachment of "Contract"'


def test_mail_expands_exactly_one_level(svc):
    inner = _eml_with(("deep.txt", b"deep text " * 10, ("text", "plain")))
    links_txt = ("\n".join(f"https://x.test/{i}" for i in range(20))).encode()
    outer = _eml_with(("pack.zip", zipped(**{"inner.eml": inner}), ("application", "zip")),
                      ("links.txt", links_txt, ("text", "plain")))
    svc.inbox.submit(adapter="t", file=outer, filename="m.eml")
    rows = [r[0] for r in svc.conn.execute("SELECT original_filename FROM inbox_items ORDER BY submitted_at")]
    assert rows == ["m.eml", "pack.zip", "links.txt"]  # no zip members, no 20 link items, no inner attachments


def test_xlsx_row_width_is_clamped(svc):
    rows = '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="XFD1" t="s"><v>1</v></c></row>'
    iid = svc.inbox.submit(adapter="t", file=_xlsx(rows), filename="w.xlsx").id
    assert isinstance(runner.process(svc, iid), Processed)
    assert len(svc.conn.execute("SELECT text FROM segments").fetchone()[0]) < 2000
