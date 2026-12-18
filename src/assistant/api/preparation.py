"""Local control surface. Never allowed by the private-session allowlist."""

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from assistant.today import daily


def _result(value):
    return JSONResponse(value, headers={"Cache-Control": "no-store"})


def _require_current(request, epoch):
    token = request.headers.get("if-match")
    if token is not None and token not in (str(epoch), f'"{epoch}"'):
        raise HTTPException(409, "Today settings changed. Review the latest choices.")


def install(app: FastAPI, prefix: str, worker: daily.Worker):
    path = prefix + "/preparation"

    @app.get(path)
    def progress():
        return _result(worker.state())

    @app.put(path)
    def configure(request: Request, body: daily.Preferences):
        with daily.connect(worker.path, write=True) as db:
            row = daily.read(db)
            _require_current(request, row["epoch"] if row else 0)
            daily.configure(db, body)
        return _result(worker.state())

    @app.post(path + "/run")
    def prepare(request: Request):
        state = worker.state()
        _require_current(request, state["epoch"])
        if not state["enabled"] or not worker.start(state["epoch"]):
            raise HTTPException(
                409, "Check your permissions or wait for the current task to finish."
            )
        return _result(worker.state())

    @app.post(path + "/project")
    def update(body: daily.Update):
        with daily.connect(worker.path, write=True) as db:
            if not daily.update(db, body):
                raise HTTPException(409, "That project changed. Check Today again.")
        return _result(worker.state())
