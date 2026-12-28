"""The door to the old program: many questions in one start. A file with a JSON list goes in, a JSON list comes out."""
import contextlib, io, json, pathlib, runpy, sys

OLD = pathlib.Path(__file__).with_name("slug.py")


def ask(title):
    sys.argv = ["slug.py", title]
    said = io.StringIO()
    with contextlib.redirect_stdout(said):
        runpy.run_path(str(OLD))
    return said.getvalue()


titles = json.loads(pathlib.Path(sys.argv[1]).read_text())
print(json.dumps([ask(title) for title in titles]))
