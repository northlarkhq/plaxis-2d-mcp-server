"""Fake plxscripting.easy.new_server with an in-memory PLAXIS 2D model."""

import os
import time


class PlxScriptingError(Exception):
    pass


class Prop(object):
    """A PLAXIS property: .value, and for staged properties a value per phase via prop[phase]."""

    def __init__(self, value, staged=None):
        self.value = value
        self._staged = staged  # dict phase name -> value, or None for a plain property
        if staged is not None:
            self.__class__ = PlxProxyIPStaged  # plxscripting's class name for a staged property

    def __getitem__(self, phase):
        if self._staged is None:
            raise PlxScriptingError("Unsuccessful command:\nProperty is not staged")
        return self._staged.get(phase.Name.value)

    def __setitem__(self, phase, value):
        if self._staged is None:
            raise PlxScriptingError("Unsuccessful command:\nProperty is not staged")
        self._staged[phase.Name.value] = value


class PlxProxyIPStaged(Prop):
    pass


class Enum(object):
    def __init__(self, text, number):
        self._text, self.value = text, number

    def strvalue(self):
        return self._text


CONDITIONS = {0: "Global level", 2: "Head", 5: "Dry"}


def conditions(value):
    if isinstance(value, Enum):
        return value
    if isinstance(value, str):
        for number, text in CONDITIONS.items():
            if text.replace(" ", "").lower() == value.replace(" ", "").lower():
                return Enum(text, number)
        raise PlxScriptingError("Unsuccessful command:\nUnknown water condition %r" % value)
    return Enum(CONDITIONS[value], value)


def is_phase(value):
    return isinstance(value, Obj) and value.TypeName.value == "Phase"


class Obj(object):
    def __init__(self, name, type_name, **props):
        object.__setattr__(self, "_props", {})
        self._props["Name"] = Prop(name)
        self._props["TypeName"] = Prop(type_name)
        for key, value in props.items():
            self._props[key] = value if isinstance(value, (Prop, Obj, list)) else Prop(value)

    def __getattr__(self, name):
        try:
            return self._props[name]
        except KeyError:
            raise AttributeError(name)

    def __setattr__(self, name, value):  # like plxscripting: an assignment is a set command
        self.setproperties(name, value)

    def __dir__(self):
        return list(self._props) + ["echo", "info", "setproperties"]

    def echo(self):
        return self.Name.value

    def setproperties(self, *args):
        if len(args) == 3 and is_phase(args[1]):
            name, phase, value = args
            prop = self._props.get(name)
            if prop is None:
                raise PlxScriptingError("Unsuccessful command:\n%s has no %s" % (self.Name.value, name))
            if name == "Conditions":
                value = conditions(value)
                prop[phase] = value
                self._props["Active"][phase] = True  # like PLAXIS: setting conditions activates them
                return "OK"
            if name in READ_ONLY:
                raise PlxScriptingError("Unsuccessful command:\n%s is read-only" % name)
            if isinstance(value, int) and not isinstance(value, bool):  # an enumeration written by its number
                known = [e for e in list(prop._staged.values()) + [prop.value]
                         if isinstance(e, Enum) and e.value == value]
                value = known[0] if known else value
            prop[phase] = value
            return "OK"
        if len(args) % 2:
            raise PlxScriptingError("Unsuccessful command:\nproperty/value pairs expected")
        for name, value in zip(args[::2], args[1::2]):
            if name in READ_ONLY:
                raise PlxScriptingError("Unsuccessful command:\n%s is read-only" % name)
            current = self._props.get(name)
            if isinstance(current, Prop) and current._staged is not None:
                raise PlxScriptingError("Unsuccessful command:\n%s is staged: give a phase" % name)
            self._props[name] = value if isinstance(value, (Obj, list)) else Prop(value)
        return "OK"


READ_ONLY = ("EA2", "EI2", "TypeName")


class Box(object):
    def __init__(self, xmin, xmax, ymin, ymax):
        self.xMin, self.xMax, self.yMin, self.yMax = Prop(xmin), Prop(xmax), Prop(ymin), Prop(ymax)

    def __dir__(self):
        return ["xMin", "xMax", "yMin", "yMax"]


def _phases():
    initial = Obj("InitialPhase", "Phase", Identification="Initial phase", Number=0, CalculationResult=1,
                  ShouldCalculate=False, PreviousPhase=Prop(None))
    p1 = Obj("Phase_1", "Phase", Identification="Wall installation", Number=1, CalculationResult=1,
             ShouldCalculate=False, PreviousPhase=Prop(initial))
    p2 = Obj("Phase_2", "Phase", Identification="Excavate to -3 m", Number=2, CalculationResult=0,
             ShouldCalculate=True, PreviousPhase=Prop(p1))
    p1._props["Deform"] = Obj("Phase_1_Deform", "Deform", MaxSteps=1000, ToleratedError=0.01)
    for p in (initial, p1, p2):
        p._props["Steps"] = [Obj("Step_%s_%d" % (p.Name.value, i), "Step") for i in range(3 if p is not p2 else 0)]
        p._props["InputSettings"] = Obj(p.Name.value + "_Settings", "Settings", DesignApproachID="")
    return [initial, p1, p2]


def new_phase(model, previous, name=None):
    numbers = [p.Number.value for p in model["Phases"]]
    number = max(numbers) + 1 if numbers else 0
    name = name or "Phase_%d" % number
    phase = Obj(name, "Phase", Identification=name, Number=number, CalculationResult=0, ShouldCalculate=True,
                PreviousPhase=Prop(previous), LogInfo="", DeformCalcType=2, PorePresCalcType=0)
    phase._props["Deform"] = Obj(name + "_Deform", "Deform", MaxSteps=1000, ToleratedError=0.01)
    phase._props["Steps"] = []
    phase._props["Reached"] = Obj(name + "_Reached", "Reached", SumMstage=0.0, SumMsf=1.0)
    phase._props["InputSettings"] = Obj(name + "_Settings", "Settings", DesignApproachID="")
    model[name] = phase
    return phase


def add_flow_boundaries(model):
    """Two flow boundaries as PLAXIS 2025 shows them: GWFlowBaseBC_1, the ground between two walls,
    seepage in the initial phase and a head of 9.5 -> 9.3 with "Start/end values" in Phase_1 (Phase_2 inherits);
    GWFlowBaseBC_2, the model base, closed throughout. Values are staged per phase, start/end values lower-case."""

    names = [p.Name.value for p in model["Phases"]]

    def staged(*values):
        return Prop(values[0], dict(zip(names, values)))

    def bc(name, behaviour, distribution, x, y, **values):
        props = {"Active": staged(False, True, None), "Behaviour": staged(*behaviour),
                 "Distribution": staged(*distribution), "x_start": staged(x[0], x[0], x[0]),
                 "x_end": staged(x[1], x[1], x[1]), "y_start": staged(y[0], y[0], y[0]),
                 "y_end": staged(y[1], y[1], y[1])}
        for key in ("Href", "Hinc", "RefPos", "h_start", "h_end", "Discharge", "Qref", "Qinc", "q_start", "q_end"):
            props[key] = staged(*values.get(key, (0.0, None, None)))
        obj = Obj(name, "StagedFeature", Parent=Prop(None), **props)
        model[name] = obj
        return obj

    seepage, head, closed = Enum("seepage", 0), Enum("head", 2), Enum("closed", 1)
    uniform, start_end = Enum("uniform", 0), Enum("start/endvalues", 4)
    model["GroundwaterFlowBCs"] = [
        bc("GWFlowBaseBC_1", (seepage, head, None), (uniform, start_end, None), (-18.5, 18.5), (9.5, 9.3),
           Href=(0.0, 9.3, None), RefPos=(9.5, 9.5, None), h_start=(0.0, 9.5, None), h_end=(0.0, 9.3, None)),
        bc("GWFlowBaseBC_2", (closed, None, None), (uniform, None, None), (-60.0, 60.0), (-40.0, -40.0)),
    ]
    return model


def build_model(program):
    phases = _phases()
    names = [p.Name.value for p in phases]
    clay = Obj("SoilMat_1", "SoilMat", Identification="Clay", SoilModel=Enum("Hardening Soil", 3),
               DrainageType=Enum("Undrained (A)", 1))
    wall = Obj("PlateMat_1", "PlateMat", Identification="Secant pile wall")
    materials = [clay, wall]
    staged = lambda first, *later: Prop(first, dict(zip(names, (first,) + later)))
    plate = Obj("Plate_1", "Plate", Identification="Wall", BoundingBox=Box(0.0, 0.0, -20.0, 0.0),
                Active=staged(False, True, None), Material=staged(wall, None, None))
    point = Obj("Point_1", "Point", x=0.0, y=0.0)
    far_point = Obj("Point_2", "Point", x=50.0, y=-30.0)
    line = Obj("Line_1", "Line", BoundingBox=Box(0.0, 0.0, -20.0, 0.0), Plate=plate)
    soil = Obj("Soil_1_1", "Soil", BoundingBox=Box(-50.0, 50.0, -30.0, 0.0), Material=staged(clay, None, None),
               Active=staged(True, None, False))
    water = Obj("WaterConditions_1_1", "WaterConditions",
                Conditions=Prop(Enum("Global level", 0), dict(zip(names, (Enum("Global level", 0), None,
                                                                          Enum("Dry", 5))))),
                Active=staged(True, None, None))
    model = {"Phases": phases, "Materials": materials, "Plates": [plate], "Points": [point, far_point],
             "Lines": [line], "Soils": [soil], "WaterConditions_1_1": water, "Polygons": [], "Boreholes": [],
             "Soillayers": [], "Geogrids": [], "NodeToNodeAnchors": [], "FixedEndAnchors": [],
             "EmbeddedBeamRows": [], "Interfaces": [], "LineLoads": [], "PointLoads": [], "LineDisplacements": [],
             "UserWaterLevels": [],
             "Model": Obj("Model", "Model", MeshStatus=Obj("MeshStatus", "MeshStatus", Status="Not generated",
                                                             NumberOfElements=0, NumberOfNodes=0))}
    for p in phases:
        p._props.setdefault("LogInfo", Prop("0" if p.CalculationResult.value == 1 else ""))
        p._props.setdefault("DeformCalcType", Prop(1 if p.Number.value == 0 else 2))
        p._props.setdefault("PorePresCalcType", Prop(0))
        p._props.setdefault("Reached", Obj(p.Name.value + "_Reached", "Reached",
                                           SumMstage=1.0 if p.CalculationResult.value == 1 else 0.0, SumMsf=1.0))
    for p in phases:
        model[p.Name.value] = p
    for obj in materials + [plate, point, far_point, line, soil]:
        model[obj.Name.value] = obj
    if program == "Input":
        model["Project"] = Obj("Project", "Project", Filename="", Title="Fake excavation", Company="",
                               UnitLength="m", UnitForce="kN", UnitTime="day")
    return model


class Global(object):
    def __init__(self, server):
        object.__setattr__(self, "_server", server)

    def _check(self):
        s = self._server
        if not s.password:
            raise PlxScriptingError("Unsuccessful command:\nmissing Code key needed for decryption")
        if s.password != os.environ.get("FAKE_PLAXIS_PASSWORD", "secret"):
            raise PlxScriptingError("Unsuccessful command:\nfailed to decrypt the request")
        delay = float(os.environ.get("FAKE_PLAXIS_DELAY", "0") or 0)
        if delay:
            time.sleep(delay)

    def __getattr__(self, name):
        self._check()
        if name == os.environ.get("FAKE_PLAXIS_SLOW_MEMBER"):
            time.sleep(float(os.environ.get("FAKE_PLAXIS_SLOW_SECONDS", "3")))
        model = self._server.model
        if model.get("_closed"):
            raise PlxScriptingError("Unsuccessful command: No active project")
        try:
            return model[name]
        except KeyError:
            raise AttributeError(name)

    def __dir__(self):
        self._check()
        return list(self._server.model) + ["save", "gotostages", "gotostructures"]

    # -- commands -------------------------------------------------------------------------------

    def _m(self):
        return self._server.model

    def _add(self, collection, prefix, type_name, **props):
        model = self._m()
        items = model.setdefault(collection, [])
        index = 1
        while "%s_%d" % (prefix, index) in model:
            index += 1
        obj = Obj("%s_%d" % (prefix, index), type_name, **props)
        items.append(obj)
        model[obj.Name.value] = obj
        return obj

    def _goto(self, mode):
        self._check()
        self._server.mode = mode
        return "OK"

    def gotosoil(self):
        return self._goto("soil")

    def gotostructures(self):
        return self._goto("structures")

    def gotomesh(self):
        return self._goto("mesh")

    def gotoflow(self):
        return self._goto("flow")

    def gotostages(self):
        return self._goto("stages")

    def _names(self):
        return [p.Name.value for p in self._m()["Phases"]]

    def _staged(self, first):
        return Prop(first, dict((n, first if i == 0 else None) for i, n in enumerate(self._names())))

    def point(self, *coordinates):
        self._check()
        made = []
        for x, y in coordinates:
            made.append(self._add("Points", "Point", "Point", x=float(x), y=float(y)))
        return made[0] if len(made) == 1 else made

    def _points(self, vertices):
        out = []
        for vertex in vertices:
            out.append(vertex if isinstance(vertex, Obj) else self.point(vertex))
        return out

    def line(self, *vertices):
        self._check()
        points = self._points(vertices)
        xs, ys = [p.x.value for p in points], [p.y.value for p in points]
        line = self._add("Lines", "Line", "Line", BoundingBox=Box(min(xs), max(xs), min(ys), max(ys)))
        return points + [line]

    def polygon(self, *vertices):
        self._check()
        xs = [v[0] for v in vertices]
        ys = [v[1] for v in vertices]
        return self._add("Polygons", "Polygon", "Polygon", BoundingBox=Box(min(xs), max(xs), min(ys), max(ys)))

    def borehole(self, x):
        self._check()
        if self._server.mode != "soil":
            raise PlxScriptingError("Unsuccessful command:\nborehole needs soil mode")
        return self._add("Boreholes", "Borehole", "Borehole", x=float(x), y=0.0)

    def soillayer(self, thickness=0):
        self._check()
        return self._add("Soillayers", "Soillayer", "Soillayer")

    def _feature(self, collection, prefix, *on):
        if self._server.mode != "structures":
            raise PlxScriptingError("Unsuccessful command:\n%s needs structures mode" % prefix)
        made = []
        if on and not isinstance(on[0], Obj):
            made = self.line(*on)
            on = (made[-1],)
        box = v_box(on[0])
        feature = self._add(collection, prefix, prefix, BoundingBox=box, Active=self._staged(False),
                            Material=self._staged(None))
        return made + [feature] if made else feature

    def plate(self, *on):
        self._check()
        return self._feature("Plates", "Plate", *on)

    def geogrid(self, *on):
        self._check()
        return self._feature("Geogrids", "Geogrid", *on)

    def n2nanchor(self, *on):
        self._check()
        return self._feature("NodeToNodeAnchors", "NodeToNodeAnchor", *on)

    def posinterface(self, *on):
        self._check()
        return self._feature("Interfaces", "PositiveInterface", *on)

    def lineload(self, *on):
        self._check()
        return self._feature("LineLoads", "LineLoad", *on)

    def setmaterial(self, features, material):
        self._check()
        for feature in features:
            feature._props["Material"] = Prop(material, dict((n, material) for n in self._names()))
        return "OK"

    def rename(self, obj, name):
        self._check()
        model = self._m()
        model.pop(obj.Name.value, None)
        obj._props["Name"] = Prop(name)
        model[name] = obj
        return "OK"

    def _material(self, type_name, prefix, *pairs):
        self._check()
        material = self._add("Materials", prefix, type_name, Identification="<NoName>")
        if pairs:
            material.setproperties(*pairs)
        return material

    def soilmat(self, *pairs):
        return self._material("SoilMat", "SoilMat", *pairs)

    def platemat(self, *pairs):
        return self._material("PlateMat", "PlateMat", *pairs)

    def anchormat(self, *pairs):
        return self._material("AnchorMat", "AnchorMat", *pairs)

    def _switch(self, items, phases, value):
        self._check()
        items = items if isinstance(items, list) else [items]
        if isinstance(phases, list) and len(phases) > 1 and os.environ.get("FAKE_PLAXIS_NO_PHASE_LISTS"):
            raise PlxScriptingError("Unsuccessful command:\nInvalid parameters")  # as PLAXIS 2025 did (M-19)
        for item in items:
            for phase in (phases if isinstance(phases, list) else [phases]):
                item.Active[phase] = value
        return "OK"

    def activate(self, items, phases):
        return self._switch(items, phases, True)

    def deactivate(self, items, phases):
        return self._switch(items, phases, False)

    def set(self, props, phase, value):
        self._check()
        for prop in props:
            prop[phase] = value
        return "OK"

    def phase(self, previous):
        self._check()
        if self._server.mode != "stages":
            raise PlxScriptingError("Unsuccessful command:\nphase needs staged construction mode")
        phase = new_phase(self._m(), previous)
        self._m()["Phases"].append(phase)
        return phase

    def insertphase(self, reference):
        self._check()
        model = self._m()
        phase = new_phase(model, reference.PreviousPhase.value)
        reference._props["PreviousPhase"] = Prop(phase)
        model["Phases"].insert(model["Phases"].index(reference), phase)
        return phase

    def delete(self, obj):
        self._check()
        model = self._m()
        if obj in model["Phases"]:
            model["Phases"].remove(obj)
        model.pop(obj.Name.value, None)
        return "OK"

    def setcurrentphase(self, phase):
        self._check()
        self._server.current_phase = phase.Name.value
        return "OK"

    def mesh(self, *args):
        self._check()
        if self._server.mode != "mesh":
            raise PlxScriptingError("Unsuccessful command:\nmesh needs mesh mode")
        status = self._m()["Model"].MeshStatus
        status._props["Status"] = Prop("Up to date")
        status._props["NumberOfElements"] = Prop(1234)
        status._props["NumberOfNodes"] = Prop(10000)
        return "Generated 1234 elements, 10000 nodes"

    def calculate(self, *phases):
        self._check()
        if self._server.mode != "stages":
            raise PlxScriptingError("Unsuccessful command:\ncalculate needs staged construction mode")
        delay = float(os.environ.get("FAKE_PLAXIS_CALC_SECONDS", "0") or 0)
        for phase in phases or [p for p in self._m()["Phases"] if p.ShouldCalculate.value]:
            folder = os.path.join(os.environ.get("TEMP", "."), "Plaxis2DXTemp")
            if not os.path.isdir(folder):
                os.makedirs(folder)
            number = phase.Number.value
            fails = "fail" in str(phase.Identification.value).lower()
            with open(os.path.join(folder, "data.convd.rr%d" % number), "w") as handle:
                handle.write("CALCULATION TYPE Plastic\n")
                for step in range(1, 4):
                    handle.write("STEP %d - ATTEMPT 1 - ITERATION 3\nGlobal force error 0.004\n"
                                 "Reached sum-MStage %.3f\nSTEP %d - SUMMARY\n" % (step, step / 3.0, step))
                    handle.flush()
                    time.sleep(delay / 3.0)
                if not fails:
                    handle.write("PHASE SUMMARY\n")
            with open(os.path.join(folder, "log.D%02d" % number), "w") as handle:
                handle.write("[General]\nErrorCode=%d\nErrorMsg=%s\nStepsCount=3\n[Other]\nX=1\n"
                             % (101 if fails else 0, "Soil body seems to collapse" if fails else "OK"))
            phase._props["CalculationResult"] = Prop(2 if fails else 1)
            phase._props["ShouldCalculate"] = Prop(False)
            phase._props["LogInfo"] = Prop("101" if fails else "0")
            phase.Reached._props["SumMstage"] = Prop(0.4 if fails else 1.0)
        return "OK"

    def view(self, phase):
        self._check()
        _MODELS[10001] = dict(self._m())  # Output now shows this project's phases
        _MODELS[10001].pop("Project", None)
        return 10001

    def setglobalwaterlevel(self, level, phase):
        self._check()
        return "OK"

    def save(self, path=None):
        self._check()
        project = self._server.model["Project"]
        target = path or project.Filename.value
        if not target:
            raise PlxScriptingError("Unsuccessful command:\nNo file name")
        with open(target, "w") as handle:
            handle.write("fake p2dx %s" % time.time())
        if not os.path.isdir(target + "dat"):
            os.makedirs(target + "dat")  # like PLAXIS: <project>.p2dxdat beside the .p2dx
        project._props["Filename"] = Prop(target)
        return "Project saved as: %s" % target


_MODELS = {}  # port -> model: like PLAXIS, every connection to one program sees the same project
_CLOSED = {}


def v_box(obj):
    box = obj._props.get("BoundingBox")
    return box if box is not None else Box(0.0, 0.0, 0.0, 0.0)


class Server(object):
    @property
    def model(self):
        return _MODELS.setdefault(self.port, build_model(self.program) if self.program else {})

    @model.setter
    def model(self, value):
        _MODELS[self.port] = value

    @property
    def closed_projects(self):
        return _CLOSED.get(self.port, 0)

    mode = "structures"
    current_phase = None

    def __init__(self, port, password):
        self.port = port
        self.password = password
        self.program = {10000: "Input", 10001: "Output"}.get(port)
        self.active = self.program is not None
        self.server_full_name = "PLAXIS 2D %s/2024.2.0.1144" % self.program if self.program else None

    def reset_caches(self):
        pass

    def open(self, path):
        time.sleep(float(os.environ.get("FAKE_PLAXIS_OPEN_DELAY", "0") or 0))
        self.model = build_model(self.program)
        if "Project" in self.model:
            self.model["Project"]._props["Filename"] = Prop(path)
        return "OK"

    def new(self):
        self.model = build_model(self.program)
        self.model["Project"]._props["Title"] = Prop("")
        return "OK"

    def close(self):
        _CLOSED[self.port] = self.closed_projects + 1
        self.model = {"Phases": [], "_closed": True}
        return "OK"

    def recover(self):
        return "OK"


def new_server(address="localhost", port=10000, timeout=5.0, request_timeout=None, password=None, error_mode=None):
    server = Server(int(port), password)
    return server, Global(server)


from . import fake_results as _fake_results  # noqa: E402

build_model = _fake_results.install(Global, Server, build_model, _MODELS)
