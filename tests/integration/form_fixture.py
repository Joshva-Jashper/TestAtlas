"""Controlled app rendered by JavaScript; shared by browser and offline Docker checks."""

import json
from pathlib import Path


def rendered_form_html():
    html = (Path(__file__).parents[1] / "fixtures/form-page.html").read_text()
    form = "<form" + html.split("<form", 1)[1].split("</form>", 1)[0] + "</form>"
    script = html.split("<script>", 1)[1].split("</script>", 1)[0]
    # This incomplete form must keep an individual draft without becoming a group.
    form += (
        '<form><label>Other<input></label><input type="hidden" value="private-form-value"></form>'
    )
    return (
        '<html><body><main id="root"></main><script>setTimeout(()=>{'
        'document.getElementById("root").innerHTML='
        + json.dumps(form)
        + ";"
        + script
        + "},50);</script></body></html>"
    )
