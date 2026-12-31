# Server modules

Drop a Python file in this folder and it is loaded when the FastAPI server
starts - provided it carries the correct `MODULE_KEY`.

## Rules

1. Every module file must define the key at the top level:

   ```python
   MODULE_KEY = "chatapp-module-key"
   ```

   The default key is `chatapp-module-key`. To use a different one, set the
   `CHATAPP_MODULE_KEY` environment variable for the server **and** update
   the modules to the same value. The key is checked by reading the file
   (no code is executed until it matches).

2. A module may define `setup(app)` (or `register(app)`). It is called once
   with the FastAPI app, so the module can add routes, middleware, startup
   hooks, background tasks, etc.

3. A module that fails to parse, has a wrong/missing key, or raises while
   loading is **skipped and logged** - the server keeps starting normally.

Two layouts are supported:

```
modules/foo.py            # loaded as "foo"
modules/foo/module.py     # loaded as "foo"; helper files may sit next to it
```

Files and folders starting with `_` are ignored (handy for notes or disabled
modules renamed to `_old.py`).

## Checking what loads

```
venv\Scripts\python.exe -m app.module_loader
```

## Example

```python
MODULE_KEY = "chatapp-module-key"

def setup(app):
    @app.get("/api/v1/modules/hello")
    def hello():
        return {"hello": "from a module"}
```
