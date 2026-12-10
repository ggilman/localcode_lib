# localcode_lib — shared engine-agnostic code for the local-codec projects
# (basalt_coder, strata_coder, ...).
#
# Usage from a project entry script, as the FIRST library imports:
#
#     from localcode_lib import brand
#     brand.configure(brand.BRAND_BASALT)
#
#     from localcode_lib import paths, console, util, system, server, ...
#
# The engine-specific half lives in the project: a data module (model table,
# defaults) and an EngineAdapter implementation (see localcode_lib.engine).
