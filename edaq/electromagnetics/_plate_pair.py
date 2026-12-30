"""Two-die capacitor used by the native solver example and agent tool."""

from shapely.geometry import box

from edaq.core import Component, Design
from edaq.electromagnetics.stack import EMDielectric, EMMetalLayer, EMStack
from edaq.electromagnetics.study import EMStudy
from edaq.pdk.providers import ReferenceTestProvider


class Plate(Component):
    def make(self):
        half = 200e-6
        self.add_geometry(box(-half, -half, half, half), "base_metal")

    def get_contact_points(self):
        return {}


def plate_model(mesh_m=80e-6):
    design = Design("plate_pair", chip_size=(800e-6, 800e-6), pdk=ReferenceTestProvider())
    design.add_chip("lid", design.chip_size)
    design.add_component(Plate, "bottom")
    design.add_component(Plate, "top", chip="lid")
    gap = 20e-6
    dielectric = EMDielectric("spacer", (-400e-6, -400e-6, 0, 400e-6, 400e-6, gap), 4.0)
    stack = EMStack(
        (dielectric,),
        (
            EMMetalLayer("main", ("base_metal",), 0.0),
            EMMetalLayer("lid", ("base_metal",), gap),
        ),
    )
    study = EMStudy(
        "capacitance",
        stack=stack,
        ground_points_m=((0, 0, 0),),
        max_element_m=mesh_m,
        padding_m=200e-6,
    )
    return design, study
