// SPDX-License-Identifier: MIT
// Used only in the disposable APFS image created by write_poster_volume_probe.
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/attr.h>
#include <unistd.h>

static void report_directory(const char *path, int request)
{
    struct attrlist attrs = { .bitmapcount = ATTR_BIT_MAP_COUNT };
    uint32_t value = 4;
    int set_error = 0;
    if (request) {
        attrs.commonattr = ATTR_CMN_DATA_PROTECT_FLAGS;
        if (setattrlist(path, &attrs, &value, sizeof(value), FSOPT_NOFOLLOW) < 0)
            set_error = errno;
    }
    struct {
        uint32_t length;
        attribute_set_t returned;
        uint32_t protection;
    } reply = {0};
    attrs.commonattr = ATTR_CMN_RETURNED_ATTRS | ATTR_CMN_DATA_PROTECT_FLAGS;
    int status = getattrlist(path, &attrs, &reply, sizeof(reply), FSOPT_NOFOLLOW);
    int get_error = status < 0 ? errno : 0;
    int present = status == 0 && reply.length == sizeof(reply) &&
                  (reply.returned.commonattr & ATTR_CMN_DATA_PROTECT_FLAGS) != 0;
    printf("{\"directory\":\"%s\",\"requested\":%s,\"set_errno\":%d,"
           "\"get_errno\":%d,\"returned\":%s,\"read_class\":",
           path, request ? "true" : "false", set_error, get_error, present ? "true" : "false");
    if (present)
        printf("%u", reply.protection);
    else
        printf("null");
    printf("}");
}

int main(int argc, char **argv)
{
    if (argc != 2 || (strcmp(argv[1], "get") && strcmp(argv[1], "set-and-get")))
        return 2;
    const char *paths[] = {"59", "59/Extensions", "59/GalleryCache"};
    printf("[");
    for (unsigned i = 0; i < sizeof(paths)/sizeof(paths[0]); i++) {
        if (i) printf(",");
        report_directory(paths[i], !strcmp(argv[1], "set-and-get"));
    }
    puts("]");
    return 0;
}
