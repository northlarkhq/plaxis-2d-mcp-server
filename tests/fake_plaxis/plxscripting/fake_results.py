"""The fake's PLAXIS Output results, plots and Input design approaches (see easy.py)."""

import json
import os

from .easy import Obj, Prop, PlxScriptingError

NODES = [0.0, -2.5, -5.0, -7.5, -10.0]  # the wall's node levels


class ResultType(Obj):
    def __init__(self, group, name, text=None):
        Obj.__init__(self, name, "ResultType")
        object.__setattr__(self, "group", group)
        object.__setattr__(self, "text", text or name)

    def echo(self):
        return "%s.%s: %s" % (self.group, self.Name.value, self.text)


class Group(Obj):
    def __init__(self, name, members):
        Obj.__init__(self, name, "ResultTypeGroup")
        for member in members:
            text = {"Utot": "|u|", "M2D": "M"}.get(member, member)
            self._props[member] = ResultType(name, member, text)

    def __getattr__(self, name):
        try:
            return self._props[name]
        except KeyError:
            raise AttributeError(name)


def result_types():
    root = Obj("ResultTypes", "ResultTypes")
    root._props["Plate"] = Group("Plate", ("X", "Y", "Nx2D", "NxEnvelopeMin2D", "NxEnvelopeMax2D", "Q2D",
                                           "QEnvelopeMin2D", "QEnvelopeMax2D", "M2D", "MEnvelopeMin2D",
                                           "MEnvelopeMax2D", "Ux", "Uy", "Utot"))
    root._props["NodeToNodeAnchor"] = Group("NodeToNodeAnchor", ("X", "Y", "N", "NEnvelopeMin", "NEnvelopeMax",
                                                                 "Ux", "Uy", "Utot"))
    root._props["Soil"] = Group("Soil", ("X", "Y", "Utot", "SigxxE"))
    return root


class Plot(Obj):
    """A model plot (Plot_1) refuses structure results; a structure plot refuses soil results."""

    def __init__(self, name, structure, phase):
        Obj.__init__(self, name, "Plot", Phase=phase, Step=Prop(None), ResultType=Prop(None),
                     PlotType="Shadings (4)", ScaleFactor=200.0, LogScaleFactor=2.3, DrawLegend=True,
                     DrawTitle=True, DrawRulers=True, DrawAxes=True, DrawFrame=True, DrawLogo=True)
        object.__setattr__(self, "structure", structure)
        object.__setattr__(self, "log", [])

    def setproperties(self, *args):
        if args[0] == "ResultType" and isinstance(args[1], ResultType):
            wants_structure = args[1].group != "Soil"
            if wants_structure != self.structure:
                raise PlxScriptingError("Unsuccessful command: Result type requires 'Structure' plot"
                                        if wants_structure else "Unsuccessful command: requires a model plot")
        self.log.append(args)
        if args[0] in ("ResultType", "Phase", "Step") and len(args) == 2:
            self._props[args[0]] = Prop(args[1])  # like PLAXIS: an object-valued property, read with .value
            return "OK"
        return Obj.setproperties(self, *args)

    def echo(self):
        rt = self.ResultType.value
        phase = self.Phase.value
        return ("Plot %s\n  ResultType: %s\n  PlotType: %s\n  Phase: named \"%s\"\n  ScaleFactor: %s\n"
                % (self.Name.value, rt.text if rt is not None else "|u|", self.PlotType.value,
                   phase.Name.value if phase is not None else "", self.ScaleFactor.value))

    def export(self, path, width, height):
        self.log.append(("export", width, height))
        with open(path, "wb") as handle:
            handle.write(b"\x89PNG\r\n\x1a\n" + b"\0" * 64)
        return "OK"

    def zoom(self, *args):
        self.log.append(("zoom",) + args)
        return "OK"

    def hide(self, obj):
        self.log.append(("hide", obj.Name.value))
        return "OK"

    def show(self, obj):
        self.log.append(("show", obj.Name.value))
        return "OK"


def add_output(model):
    """Output's view of the fake project: whole structures, steps, results, plots."""

    phases = model["Phases"]
    step = 1
    for phase in phases:
        count = 3 if phase.CalculationResult.value == 1 else 0  # Phase_2 is not calculated: no steps
        steps = []
        for i in range(count):
            s = Obj("Step_%d" % step, "Step")
            s._props["Reached"] = Obj("Reached_s%d" % step, "Reached", SumMstage=(i + 1) / 3.0, SumMsf=1.0)
            steps.append(s)
            model[s.Name.value] = s
            step += 1
        phase._props["Steps"] = steps
        phase._props["InputSettings"] = Obj(phase.Name.value + "_Settings", "Settings",
                                            DesignApproachID="DA1C1" if phase.Number.value == 1 else "")
    model["Plates"] = [Obj("Plate_1", "Plate")]
    model["NodeToNodeAnchors"] = [Obj("NodeToNodeAnchor_1", "NodeToNodeAnchor")]
    model["CurvePoints"] = []
    model["Node_A"] = Obj("Node_A", "CurvePoint")
    for collection in ("Plates", "NodeToNodeAnchors"):
        for item in model[collection]:
            model[item.Name.value] = item
    model["ResultTypes"] = result_types()
    plot = Plot("Plot_1", False, Prop(phases[1]))
    model["Plots"] = [plot]
    model["Plot_1"] = plot


def _phase_number(target):
    number = getattr(target, "_props", {}).get("Number")
    if number is not None:
        return number.value
    return 1  # a step of Phase_1


def _values(model, obj, target, rtype, location):
    steps = target._props.get("Steps")
    if steps is not None and not steps.__len__():
        return [0.0] * len(NODES)  # like PLAXIS: zeros for a phase without results
    n = _phase_number(target)
    group, name = rtype.group, rtype.Name.value
    if obj is None:
        items = model["Plates"] if group == "Plate" else model["NodeToNodeAnchors"]
        out = []
        for item in items:
            values = _values(model, item, target, rtype, location)
            if isinstance(values, str):
                continue
            out.extend(values)
        return out
    if group == "NodeToNodeAnchor":
        if n == 0:
            return "The element is not active in this phase"
        return {"X": [0.0, 10.0], "Y": [-2.0, -2.0], "N": [-100.0 * n] * 2}.get(name, [n * 0.001] * 2)
    if n == 0 and name not in ("X", "Y"):
        return [0.0] * len(NODES)
    table = {"X": [0.0] * len(NODES), "Y": list(NODES)}
    if name in table:
        return table[name]
    base = {"M2D": 30.0, "Q2D": 10.0, "Nx2D": -50.0, "Ux": 0.002, "Uy": -0.001, "Utot": 0.003}.get(name.replace(
        "EnvelopeMin", "").replace("EnvelopeMax", ""), 1.0)
    return [base * n * (1 + i) * (1.1 if "Max" in name else 0.9 if "Min" in name else 1.0)
            for i in range(len(NODES))]


def install(Global, Server, build_model, models):
    original_build = build_model

    def build(program):
        model = original_build(program)
        if program == "Output":
            add_output(model)
        elif program == "Input":
            add_design_approaches(model)
        return model

    def getresults(self, *args):
        self._check()
        if len(args) == 4:
            obj, target, rtype, location = args
        else:
            obj, (target, rtype, location) = None, args
        values = _values(self._m(), obj, target, rtype, location)
        return values if isinstance(values, str) else list(values)

    def getsingleresult(self, target, rtype, point):
        self._check()
        x, y = point
        if y < -30:
            return "Not found"
        return float(x) + abs(float(y)) * _phase_number(target)

    def getcurveresults(self, point, step, rtype):
        self._check()
        return 0.01 * int(step.Name.value.split("_")[1])

    def structureplot(self, *objects):
        self._check()
        model = self._m()
        plot = Plot("Plot_%d" % (len(model["Plots"]) + 1), True, Prop(model["Phases"][1]))
        model["Plots"].append(plot)
        model[plot.Name.value] = plot
        return plot

    def adddesignapproachmateriallink(self, *triples):
        self._check()
        if len(triples) % 3:
            raise PlxScriptingError("Unsuccessful command: triples expected")
        self._m().setdefault("_links", []).extend(triples)
        return "OK"

    for name, func in (("getresults", getresults), ("getsingleresult", getsingleresult),
                       ("getcurveresults", getcurveresults), ("structureplot", structureplot),
                       ("adddesignapproachmateriallink", adddesignapproachmateriallink)):
        setattr(Global, name, func)
    return build


class Approach(Obj):
    def setmetadata(self, key, value):
        raw = self.Metadata.value
        data = json.loads(raw) if raw else {}
        data[key] = value
        self._props["Metadata"] = Prop(json.dumps(data))
        return "OK"


def add_design_approaches(model):
    def table(kind, factors):
        rows = []
        for i, (text, factor) in enumerate(factors):
            label = Obj("%sFactorLabel_%d" % (kind, i + 1), "%sFactorLabel" % kind, Identification=text)
            model[label.Name.value] = label
            rows.append(Obj("%sEntry_%d" % (kind, i + 1), "FactorEntry", Description=label, Factor=factor))
        return _ListProp(rows)

    c1 = Approach("DesignApproach_1", "DesignApproach", Identification="DA1C1", Metadata="",
                  MaterialFactorTable=table("Material", (("Weight", 1.0), ("Effective strength", 1.0))),
                  LoadFactorTable=table("Load", (("Variable unfavourable", 1.3),)))
    c2 = Approach("DesignApproach_2", "DesignApproach", Identification="DA1C2", Metadata="",
                  MaterialFactorTable=table("Material", (("Weight", 1.0), ("Effective strength", 1.25))),
                  LoadFactorTable=table("Load", (("Variable unfavourable", 1.11),)))
    model["DesignApproaches"] = [c1, c2]
    for a in (c1, c2):
        model[a.Name.value] = a
    model["Phase_1"]._props["DesignApproach"] = Prop(c1)
    model["Phase_2"]._props["DesignApproach"] = Prop(None)
    names = [p.Name.value for p in model["Phases"]]
    load = Obj("LineLoad_1", "LineLoad", Active=Prop(False, dict(zip(names, (False, True, None)))),
               LoadFactorLabel=Prop(None, dict(zip(names, (None, None, None)))))
    model["LineLoads"] = [load]
    model["LineLoad_1"] = load
    model["Materials"][0]._props["cref"] = Prop(5.0)
    model["Materials"][0]._props["phi"] = Prop(30.0)


class _ListProp(list):
    """Like PLAXIS's factor tables: a listable property whose own .value is a number."""

    value = -1
