"""Shapes and the page's own structured data: JSON-LD is read in code, cited like any text, and the
generic note stays exactly as it was."""
import json

from pith.domain.models import SegmentIn
from pith.pipeline import note, runner, shapes, structured
from pith.worker import Processed
from stubs.http_fixture_server import FixtureServer, Route
from test_note import Fake, reg

RECIPE = {
    "@context": "https://schema.org", "@type": "Recipe", "name": "Weeknight Lentil Soup",
    "recipeYield": "4 servings", "prepTime": "PT15M", "cookTime": "PT1H5M",
    "recipeIngredient": ["1 cup red lentils", "1 onion, diced", "2 cloves garlic", "4 cups vegetable stock"],
    "recipeInstructions": [
        {"@type": "HowToStep", "text": "Sweat the onion and garlic in oil for 5 minutes."},
        {"@type": "HowToSection", "itemListElement": [
            {"@type": "HowToStep", "text": "Add the lentils and stock, then simmer for 25 minutes."},
            {"@type": "HowToStep", "text": "Blend half of the soup and season."}]}],
}
JOB = {
    "@type": "JobPosting", "title": "Backend Engineer", "hiringOrganization": {"name": "Acme Robotics"},
    "jobLocation": {"address": {"addressLocality": "Berlin", "addressCountry": "DE"}},
    "jobLocationType": "TELECOMMUTE",
    "baseSalary": {"currency": "EUR", "value": {"minValue": 70000, "maxValue": 90000, "unitText": "YEAR"}},
    "datePosted": "2026-11-01", "validThrough": "2026-12-15", "employmentType": "FULL_TIME",
    "description": "<p>Build services in Go and Postgres.</p>",
}
PAD = "<p>" + "Some visible words about nothing in particular. " * 8 + "</p>"


def page(*entities, body=PAD):
    scripts = "".join(f'<script type="application/ld+json">{json.dumps(e)}</script>' for e in entities)
    name = (entities[0].get("name") or entities[0].get("title") or entities[0].get("headline") or "Page")
    return f"<html><head><title>{name}</title>{scripts}</head><body><main><h1>{name}</h1>{body}</main></body></html>"


def test_json_ld_handles_graph_lists_type_arrays_and_bad_json():
    html = ('<script type="application/ld+json">{bad json</script>'
            f'<script type="application/ld+json">{json.dumps({"@graph": [RECIPE, {"@type": ["Thing", "Product"], "name": "X"}]})}</script>'
            f'<script type="application/ld+json">{json.dumps([JOB])}</script>')
    kinds = [structured.best_record([e]).kind for e in structured.json_ld(html)]
    assert kinds == ["recipe", "product", "job"]


def test_iso_duration_and_salary_are_readable():
    assert structured.duration("PT1H5M") == "1 h 5 min" and structured.duration("PT45M") == "45 min"
    assert structured.duration("about an hour") == "about an hour"
    r = structured.best_record([JOB])
    assert ("Pay", "70000 to 90000 EUR per year") in r.fields
    assert ("Location", "Remote, Berlin, DE") in r.fields and ("Deadline", "2026-12-15") in r.fields


def test_recipe_record_is_complete_and_renders_every_value():
    r = structured.best_record([RECIPE])
    assert r.complete() and len(r.steps) == 3 and len(r.ingredients) == 4
    text = structured.render(r)
    assert "Prep time: 15 min" in text and "Cook time: 1 h 5 min" in text and "- 1 cup red lentils" in text


def test_no_shape_prompt_is_unchanged():
    """Regression gate: without a shape the model sees exactly the generic prompt."""
    fake = Fake([{"context": "Lentil soup", "units": [{"type": "fact", "text": "Simmer 25 minutes"}],
                  "entities": [], "gaps": []}])
    segs = [SegmentIn(0, "Simmer the lentil soup for 25 minutes.", "char=0-40")]
    note.build(reg(fake), segs, title="Soup")
    assert fake.calls[0][0]["content"] == note.PROMPT.format(intent="")
    assert shapes.prompt_rules(None) == "" and shapes.prompt_rules("nonsense") == ""


def test_shape_rules_are_added_to_the_prompt_only_for_that_shape():
    fake = Fake([{"context": "x", "units": [{"type": "fact", "text": "Simmer 25 minutes"}],
                  "entities": [], "gaps": []}])
    segs = [SegmentIn(0, "Simmer the lentil soup for 25 minutes.", "char=0-40")]
    note.build(reg(fake), segs, title="Soup", shape="recipe")
    assert shapes.SHAPES["recipe"].rules in fake.calls[0][0]["content"]


def test_complete_structured_data_needs_no_model_and_is_cited(svc):
    """A recipe page becomes a full note with ingredients and ordered steps, zero model calls."""
    with FixtureServer({"/r": Route(page(RECIPE).encode(), 200, "text/html")}) as srv:
        iid = svc.inbox.submit(adapter="t", text=srv.base + "/r").id
        assert isinstance(runner.process(svc, iid), Processed)
    row = svc.conn.execute("SELECT * FROM knowledge_items WHERE kind='note'").fetchone()
    body = row["body"]
    assert "## Ingredients" in body and "- 1 cup red lentils" in body and "## Steps" in body
    assert "1. Sweat the onion and garlic in oil for 5 minutes." in body
    assert "- **Servings:** 4 servings" in body
    data = json.loads(row["data_json"])
    assert data["shape"] == "recipe" and data["read_as"] == "Recipe" and data["stats"]["calls"] == 0
    locs = [r["locator"] for r in svc.conn.execute("SELECT locator FROM segments ORDER BY id")]
    assert "structured" in locs[0]


def test_job_posting_reads_fields_without_a_model(svc):
    with FixtureServer({"/j": Route(page(JOB).encode(), 200, "text/html")}) as srv:
        iid = svc.inbox.submit(adapter="t", text=srv.base + "/j").id
        assert isinstance(runner.process(svc, iid), Processed)
    body = svc.conn.execute("SELECT body FROM knowledge_items WHERE kind='note'").fetchone()[0]
    assert "- **Role:** Backend Engineer" in body and "- **Company:** Acme Robotics" in body
    assert "- **Pay:** 70000 to 90000 EUR per year" in body


def test_paywalled_page_is_rescued_from_its_article_body(svc):
    art = {"@type": "NewsArticle", "headline": "Council votes",
           "articleBody": "The council voted 7 to 2 on Tuesday. " * 12}
    wall = "<p>Subscribe to continue reading.</p>"
    with FixtureServer({"/p": Route(page(art, body=wall).encode(), 200, "text/html")}) as srv:
        iid = svc.inbox.submit(adapter="t", text=srv.base + "/p").id
        assert isinstance(runner.process(svc, iid), Processed)
    assert "voted 7 to 2" in "\n".join(r["text"] for r in svc.conn.execute("SELECT text FROM segments"))


def test_incomplete_structured_data_is_merged_with_model_units():
    thin = {"@type": "Product", "name": "Pocket Scale", "brand": {"name": "Weighwell"}}
    rec = structured.best_record([thin])
    fake = Fake([{"context": "Pocket scale", "units": [
        {"type": "fact", "text": "Weighs up to 500 g in 0.1 g steps"}], "entities": [], "gaps": []}])
    segs = [SegmentIn(0, structured.render(rec), "structured"),
            SegmentIn(1, "The Pocket Scale by Weighwell weighs up to 500 g in 0.1 g steps. Batteries included.",
                      "body")]
    st = {"units": structured.units(rec), "complete": False, "label": "Product"}
    cands, _ = note.build(reg(fake), segs, title="Pocket Scale", shape="record", structured=st)
    assert "**Name:** Pocket Scale" in cands[0].body and "Weighs up to 500 g" in cands[0].body
    assert cands[0].data["read_as"] == "Product"


def test_reader_gets_the_label_for_how_the_item_was_read(svc):
    from pith.dashboard import api
    with FixtureServer({"/r": Route(page(RECIPE).encode(), 200, "text/html")}) as srv:
        iid = svc.inbox.submit(adapter="t", text=srv.base + "/r").id
        runner.process(svc, iid)
    nid = svc.conn.execute("SELECT id FROM knowledge_items WHERE kind='note'").fetchone()[0]
    assert api.item_detail(svc, nid)["read_as"] == "Recipe"


def test_site_wide_business_markup_does_not_take_over_an_article(svc):
    """A blog post on a site whose every page carries LocalBusiness data is still read as an article."""
    biz = {"@type": "LocalBusiness", "name": "Corner Cafe", "address": {"streetAddress": "1 Main St"},
           "telephone": "555-0100", "priceRange": "$$"}
    post = "<p>" + "The sourdough starter needs feeding every twelve hours at room temperature. " * 6 + "</p>"
    html = page(biz, body=post).replace("<title>Corner Cafe</title>", "<title>How to feed a starter</title>") \
        .replace("<h1>Corner Cafe</h1>", "<h1>How to feed a starter</h1>")
    with FixtureServer({"/b": Route(html.encode(), 200, "text/html")}) as srv:
        iid = svc.inbox.submit(adapter="t", text=srv.base + "/b").id
        assert isinstance(runner.process(svc, iid), Processed)
    assert "Corner Cafe" not in segs_text(svc) and svc.inbox.get(iid)["content_type"] == "web"
    row = svc.conn.execute("SELECT data_json FROM knowledge_items WHERE kind IN ('note','summary')").fetchone()
    assert "Place" not in (json.loads(row[0]).get("read_as") or "")


def segs_text(svc):
    return "\n".join(r["text"] for r in svc.conn.execute("SELECT text FROM segments"))


MICRO = """<html><head><title>Pancakes</title></head><body><main><div itemscope itemtype="https://schema.org/Recipe">
<h1 itemprop="name">Pancakes</h1><meta itemprop="recipeYield" content="8 pancakes">
<time itemprop="prepTime" datetime="PT10M">10 min</time>
<ul><li itemprop="recipeIngredient">1 cup flour</li><li itemprop="recipeIngredient">1 egg</li>
<li itemprop="recipeIngredient">1 cup milk</li></ul>
<ol><li itemprop="recipeInstructions">Whisk everything together.</li>
<li itemprop="recipeInstructions">Fry a ladle of batter for 2 minutes per side.</li></ol>
</div></main></body></html>"""


def test_microdata_is_read_like_json_ld(svc):
    ents = structured.microdata(MICRO)
    r = structured.best_record(ents)
    assert r.kind == "recipe" and len(r.ingredients) == 3 and len(r.steps) == 2
    assert ("Prep time", "10 min") in r.fields and ("Servings", "8 pancakes") in r.fields
    with FixtureServer({"/m": Route(MICRO.encode(), 200, "text/html")}) as srv:
        iid = svc.inbox.submit(adapter="t", text=srv.base + "/m").id
        assert isinstance(runner.process(svc, iid), Processed)
    body = svc.conn.execute("SELECT body FROM knowledge_items WHERE kind='note'").fetchone()[0]
    assert "## Ingredients" in body and "- 1 cup flour" in body and "1. Whisk everything together." in body


def test_microdata_nested_scopes_and_garbage(svc):
    html = ('<div itemscope itemtype="https://schema.org/Product"><span itemprop="name">Lamp</span>'
            '<div itemprop="offers" itemscope itemtype="https://schema.org/Offer"><span itemprop="price">19.90</span>'
            '<meta itemprop="priceCurrency" content="EUR"></div></div><div itemscope><p>no type</p>')
    r = structured.best_record(structured.microdata(html))
    assert ("Price", "19.90 EUR") in r.fields and structured.microdata("<<<not html") == []


def test_listing_page_with_many_products_is_not_one_product(svc):
    items = "".join(f'<div itemscope itemtype="https://schema.org/Product"><span itemprop="name">Lamp {n}</span>'
                    f'<span itemprop="price">{n}.00</span><span itemprop="brand">B{n}</span></div>' for n in range(1, 4))
    html = f"<html><head><title>All lamps</title></head><body><main><h1>All lamps</h1><p>{'Browse our shop. ' * 20}</p>{items}</main></body></html>"
    with FixtureServer({"/l": Route(html.encode(), 200, "text/html")}) as srv:
        iid = svc.inbox.submit(adapter="t", text=srv.base + "/l").id
        assert isinstance(runner.process(svc, iid), Processed)
    row = svc.conn.execute("SELECT data_json FROM knowledge_items WHERE kind IN ('note','summary')").fetchone()
    assert "Product" not in (json.loads(row[0]).get("read_as") or "")
