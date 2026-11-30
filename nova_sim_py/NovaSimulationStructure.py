import os
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from .NovaParameterSet import NovaParameterSet
from .lib import dll, NovaLib
from ctypes import c_void_p, c_bool, c_char_p, CFUNCTYPE, c_double

class NovaSimulationStructure:

    def __init__(self):

        self.modifiers = [] # to keep modifier function alive
        self._ssp_models = {}
        self._ssp_connections = []
        self._ssp_unsupported = []

        create_simulation_structure = dll.nova_simulation_structure_create
        create_simulation_structure.restype = c_void_p

        self._add_model = dll.nova_simulation_structure_add_model
        self._add_model.argtypes = [c_void_p, c_char_p, c_char_p]
        self._add_model.restype = c_bool

        self._add_parameter_set = dll.nova_simulation_structure_add_parameter_set
        self._add_parameter_set.argtypes = [c_void_p, c_char_p, c_void_p]
        self._add_parameter_set.restype = c_bool

        self._make_int_connection = dll.nova_simulation_structure_make_int_connection
        self._make_int_connection.argtypes = [c_void_p, c_char_p, c_char_p]

        self._make_real_connection_mod = dll.nova_simulation_structure_make_real_connection_mod
        self._make_real_connection_mod.argtypes = [c_void_p, c_char_p, c_char_p, CFUNCTYPE(c_double, c_double)]

        self._make_real_connection = dll.nova_simulation_structure_make_real_connection
        self._make_real_connection.argtypes = [c_void_p, c_char_p, c_char_p]

        self._make_string_connection = dll.nova_simulation_structure_make_string_connection
        self._make_string_connection.argtypes = [c_void_p, c_char_p, c_char_p]

        self._make_bool_connection = dll.nova_simulation_structure_make_bool_connection
        self._make_bool_connection.argtypes = [c_void_p, c_char_p, c_char_p]

        self._make_vector_connection = dll.nova_simulation_structure_make_vector_connection
        self._make_vector_connection.argtypes = [c_void_p, c_char_p, c_char_p]


        self._handle = create_simulation_structure()
        if self._handle is None:
            raise Exception(NovaLib.get_last_error())

    def add_model(self, instance_name: str, uri: str | os.PathLike):
        if isinstance(uri, os.PathLike):
            uri = os.fspath(uri)
        is_proxy = uri.startswith("proxyfmu") and "file=" in uri
        fmu_path = None if is_proxy else Path(uri).absolute()
        if not self._add_model(self.handle, instance_name.encode(), uri.encode()):
            raise Exception(NovaLib.get_last_error())
        if fmu_path is None:
            self._ssp_unsupported.append(f"proxy FMU {instance_name!r}")
        else:
            self._ssp_models[instance_name] = fmu_path

    def add_parameter_set(self, name: str, parameters: NovaParameterSet | dict[str, any]):
        if isinstance(parameters, NovaParameterSet):
            result = self._add_parameter_set(self.handle, name.encode(), parameters.handle)
            self._ssp_unsupported.append(f"parameter set {name!r}")
            return result
        elif isinstance(parameters, dict):
            with (NovaParameterSet()) as params:
                for key, value in parameters.items():
                    if isinstance(value, bool):
                        params.add_bool(key, value)
                    elif isinstance(value, float):
                        params.add_real(key, value)
                    elif isinstance(value, int):
                        params.add_int(key, value)
                    elif isinstance(value, str):
                        params.add_string(key, value)
                    else:
                        raise Exception("Illegal value type. Must be int, float, bool or str")
                return self.add_parameter_set(name, params)

        else:
            raise Exception("Illegal parameter type. Must be NovaParameterSet or dict")


    def make_real_connection(self, source: str, sink: str, modifier = None):

        if modifier is not None:
            @CFUNCTYPE(c_double, c_double)
            def _modifier(value: float) -> float:
                return modifier(value)

            self.modifiers.append(_modifier)
            self._make_real_connection_mod(self.handle, source.encode(), sink.encode(), _modifier)
            self._ssp_unsupported.append(f"Python modifier on {source} -> {sink}")

        else:
            self._make_real_connection(self.handle, source.encode(), sink.encode())
            self._ssp_connections.append((source, sink, "Real"))

    def make_int_connection(self, source: str, sink: str):
        self._make_int_connection(self.handle, source.encode(), sink.encode())
        self._ssp_connections.append((source, sink, "Integer"))

    def make_string_connection(self, source: str, sink: str):
        self._make_string_connection(self.handle, source.encode(), sink.encode())
        self._ssp_connections.append((source, sink, "String"))

    def make_bool_connection(self, source: str, sink: str):
        self._make_bool_connection(self.handle, source.encode(), sink.encode())
        self._ssp_connections.append((source, sink, "Boolean"))
    
    def make_vector_connection(self, source: str, sink: str):
        self._make_vector_connection(self.handle, source.encode(), sink.encode())
        self._ssp_unsupported.append(f"vector connection {source} -> {sink}")

    def export_ssp(self, path: str | os.PathLike) -> None:
        """Write a self-contained SSP 1.0 package for this structure."""
        if self.handle is None:
            raise RuntimeError("Simulation structure has been freed")
        if self._ssp_unsupported:
            raise ValueError("SSP export does not support: " + ", ".join(self._ssp_unsupported))

        target = Path(path).absolute()
        if target.suffix.lower() != ".ssp":
            raise ValueError("SSP export requires a .ssp output path")

        root = ET.Element("ssd:SystemStructureDescription", {
            "xmlns:ssd": "http://ssp-standard.org/SSP1/SystemStructureDescription",
            "xmlns:ssc": "http://ssp-standard.org/SSP1/SystemStructureCommon",
            "name": target.stem,
            "version": "1.0",
        })
        system = ET.SubElement(root, "ssd:System", name=target.stem)

        components = {}
        resources = {}
        if self._ssp_models:
            elements = ET.SubElement(system, "ssd:Elements")
            for instance, fmu_path in self._ssp_models.items():
                if not instance:
                    raise ValueError("SSP export requires a nonempty FMU instance name")
                if fmu_path not in resources:
                    if not fmu_path.is_file():
                        raise FileNotFoundError(f"FMU for {instance!r} is missing: {fmu_path}")
                    resources[fmu_path] = f"resources/{len(resources) + 1}.fmu"
                components[instance] = ET.SubElement(
                    elements, "ssd:Component", name=instance, source=resources[fmu_path]
                )

        connector_groups = {}
        connector_definitions = {}

        def add_connector(endpoint, kind, signal_type):
            instance, _, variable = endpoint.partition("::")
            if instance not in components or not variable:
                raise ValueError(f"Invalid SSP connection endpoint: {endpoint!r}")

            key = instance, variable
            definition = kind, signal_type
            if key in connector_definitions:
                if connector_definitions[key] != definition:
                    raise ValueError(f"Conflicting SSP connector definitions for {endpoint!r}")
                return key

            if instance not in connector_groups:
                connector_groups[instance] = ET.SubElement(components[instance], "ssd:Connectors")
            connector = ET.SubElement(
                connector_groups[instance], "ssd:Connector", name=variable, kind=kind
            )
            ET.SubElement(connector, f"ssc:{signal_type}")
            connector_definitions[key] = definition
            return key

        if self._ssp_connections:
            connections = ET.SubElement(system, "ssd:Connections")
            for source, sink, signal_type in self._ssp_connections:
                start_element, start_connector = add_connector(source, "output", signal_type)
                end_element, end_connector = add_connector(sink, "input", signal_type)
                ET.SubElement(
                    connections, "ssd:Connection",
                    startElement=start_element, startConnector=start_connector,
                    endElement=end_element, endConnector=end_connector,
                )

        ssd = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        with TemporaryDirectory(dir=target.parent) as directory:
            temporary = Path(directory) / target.name
            with ZipFile(temporary, "w", strict_timestamps=False) as archive:
                archive.writestr("SystemStructure.ssd", ssd)
                for fmu_path, member in resources.items():
                    archive.write(fmu_path, member)
            temporary.replace(target)

    @property
    def handle(self):
        return self._handle

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.free()

    def free(self):
        if not self._handle is None:
            simulation_structure_destroy = dll.nova_simulation_structure_destroy
            simulation_structure_destroy.argtypes = [c_void_p]

            simulation_structure_destroy(self._handle)
            self._handle = None
            self.modifiers.clear()

    def __del__(self):
        self.free()

