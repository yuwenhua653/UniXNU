"""Install read-only PosterBoard getattrlist observations on the Myron target."""
from pathlib import Path
import shutil


def apply(board, replace):
    here = Path(__file__).resolve().parent
    patches = board / "patches/xnu"
    patch = here / "myron-poster-attributes.patch"
    shutil.copyfile(patch, patches / patch.name)
    with (patches / "series").open("a") as series:
        series.write(patch.name + "\n")
    package = board / "package"
    shutil.copyfile(here / "MyronPosterAttributes.h", package / "MyronPosterAttributes.h")
    snapshot = package / "MyronLogSnapshot.h"
    replace(snapshot, "size_t myron_boot_log_snapshot(char *out,size_t cap) {",
            '#include "MyronPosterAttributes.h"\nsize_t myron_boot_log_snapshot(char *out,size_t cap) {')
    replace(snapshot, ' log_number(out,cap,&at,"first_reboot=",',
            ' myron_log_poster_attrs(out,cap,&at);\n log_number(out,cap,&at,"first_reboot=",')
