"""Run actual provider loops in separate interpreters with metrics only."""

import os
import subprocess
import sys

import pytest


@pytest.mark.parametrize("backend", ["qt6", "tk"])
def test_provider(tmp_path, backend):
    if (
        backend == "tk"
        and sys.platform.startswith("linux")
        and not os.environ.get("DISPLAY")
    ):
        pytest.skip("Tk requires a display")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
from pathlib import Path
from gadren.desktop import mounted,LIST,ToolLink
from gadren.feed import Monitor
from gadren.store import Machine
from gadren.panels import _state,inspector_form,process_form
root=Path(sys.argv[1])
backend=sys.argv[2]
if backend=='tk':
    import tkinter
    original=tkinter.Tk.loadtk
    def hide(self,*args,**kwargs):
        original(self,*args,**kwargs)
        self.withdraw()
    tkinter.Tk.loadtk=hide
monitor=Monitor(root,Machine(interval_ms=500,metrics_only=True))
try:
    name=monitor.start()
    with mounted(root,name,backend) as (desk,native,source):
        assert [tab.tool_id for tab in desk.sessions.values()]==[LIST]
        menu=desk.host.menu()
        settings=[item for item in menu if item.id=="gryth.settings"]
        assert len(settings)==1 and settings[0].enabled and settings[0].label=="Settings"
        desk.host.module.run(native,desk.host,2.3)
        assert not desk.errors,desk.errors
        page=next(v for v in desk.host.views.values() if v.kind=="page")
        assert not {"pages","backpage","more"}.intersection(page.items)
        assert len(page.table.data.rows)==len(page.table.data.view.sample.rows)>11
        for key in ("sort-name","sort-pid","sort-cpu","sort-rss"):
            control=page.controls[key]
            numeric=key != "sort-name"
            if backend=="qt6":
                assert ("text-align:right" if numeric else "text-align:left") in control.styleSheet()
            elif backend=="tk":
                anchor=page.style.lookup(control.cget("style"),"anchor")
                assert str(anchor)==("e" if numeric else "w"), (key,repr(anchor),control.cget("style"))
        assert source.latest.sample.seq>0
        page.table.open_row(0)
        assert len(desk.sessions)==2 and not desk.errors,desk.errors
        first,second=desk.sessions.values()
        assert second.params["pid"]>=0
        desk.open(ToolLink(LIST))
        third=list(desk.sessions.values())[-1]
        _state(first).choose("rss")
        _state(first).search("an impossible filter")
        assert _state(third).query=="" and _state(third).sort=="cpu"
        desk.delivery.drain()
        assert any(item.id=="process" for item in inspector_form(second))
        assert any(item.id=="unavailable" for item in inspector_form(second))
        data=next(item.value for item in process_form(third) if item.id=="results")
        index=next(n for n in (0,1) if data.rows[n].pid!=second.params["pid"])
        desk.open(data.link(index))
        fourth=list(desk.sessions.values())[-1]
        assert len(desk.sessions)==4
        assert fourth.params["pid"]!=second.params["pid"]
        desk.delivery.drain()
        assert any(item.id=="process" for item in inspector_form(fourth))
        for tab in (second,third,fourth,first):
            desk.workbench.detach(tab.id)
            floating=desk.workbench.presentation.floating
            assert len(floating)==1
            desk.workbench.dock(floating[0])
            assert not desk.workbench.presentation.floating
        settings[0].action()
        assert [tab.tool_id for tab in desk.sessions.values()].count("gryth.settings")==1
        assert not desk.errors,desk.errors
    assert monitor.thread.is_alive()
finally:
    monitor.close()
assert not monitor.thread.is_alive()
""",
            str(tmp_path),
            backend,
        ],
        env=env,
        timeout=30,
        check=True,
    )
