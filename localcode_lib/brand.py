# Brand: every product/engine-specific name the shared code needs.
#
# A project (basalt_coder, strata_coder, ...) configures the library before
# importing anything else from it:
#
#     from localcode_lib import brand
#     brand.configure(brand.BRAND_BASALT)          # or its own Brand(...)
#
# Importing localcode_lib.paths or anything below it before configure() raises
# RuntimeError - the entry script's first library import must be brand's.
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Brand:
    # --- product identity -------------------------------------------------
    product: str                 # "basalt-coder": app-data dir name, user agent,
                                 # log/lock messages, release-asset stem
    engine_key: str              # "basalt": state.json/engine-feed naming, container tags
    engine_display: str          # "Basalt": user-facing prose
    alias: str                   # "bcode": the shell alias installed for the user
    legacy_aliases: tuple = ()   # older alias names to strip when installing (e.g. ("scode",))

    # --- repos ------------------------------------------------------------
    coder_repo: str = ""         # "ggilman/basalt_coder": self-update + release zip
    engine_repo: str = ""        # "jesdga95/basalt": engine releases/update checks
    engine_org: str = ""         # display name of the engine upstream

    # --- cli surface ------------------------------------------------------
    engine_isolation_flag: str = "EngineIsolation"
                                 # the parser flag each project gives the engine-isolation
                                 # mode; the shared help text and failure hints name it
                                 # (Basalt: -EngineIsolation, Strata: -StrataIsolation)

    # --- environment ------------------------------------------------------
    @property
    def env_prefix(self):
        # "BASALT" -> BASALT_API_KEY, BASALT_ALLOWED_HOSTS, ...
        return self.engine_key.upper().replace("-", "_")

    def env(self, name):
        return "%s_%s" % (self.env_prefix, name)

    # --- derived names ----------------------------------------------------
    @property
    def unpack_dir_name(self):
        return "%s-unpack" % self.product

    @property
    def offline_bundle_dir(self):
        return os.path.join("~", "Documents", "%s-offline-bundle" % self.engine_key)

    @property
    def user_agent(self):
        return self.product

    @property
    def sandbox_network(self):
        return "%s-sandbox" % self.product

    def sandbox_image(self, kind, tag=None):
        # kind: "opencode" | "engine"; tag: version or recipe rev appended to
        # the image name, e.g. "basalt-coder-opencode:v1.2.3-r2"
        name = "%s-%s" % (self.product, kind)
        return name if not tag else "%s:%s" % (name, tag)


# The Brand the library runs with; set by brand.configure().
BRAND = None


def configure(brand):
    """Set the active Brand. Must be called before any other localcode_lib import."""
    global BRAND
    BRAND = brand


def get():
    if BRAND is None:
        raise RuntimeError(
            "localcode_lib brand not configured: the entry script must call "
            "localcode_lib.brand.configure(<Brand>) before importing anything else "
            "from localcode_lib")
    return BRAND


# Presets live here so every project names its brand from one place; project
# code may equally construct its own Brand(...) and pass it to configure().
BRAND_BASALT = Brand(
    product="basalt-coder",
    engine_key="basalt",
    engine_display="Basalt",
    alias="bcode",
    legacy_aliases=("scode",),
    coder_repo="ggilman/basalt_coder",
    engine_repo="jesdga95/basalt",
    engine_org="jesdga95",
)

BRAND_STRATA = Brand(
    product="strata-coder",
    engine_key="strata",
    engine_display="Strata",
    alias="scode",
    legacy_aliases=("s2code",),
    coder_repo="ggilman/strata_coder",
    engine_repo="Niko1221/Strata",
    engine_org="Niko1221",
    engine_isolation_flag="StrataIsolation",
)
