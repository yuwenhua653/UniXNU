// SPDX-License-Identifier: MIT
// Only the first backboardd CoreAnimation pipeline abort writes this record.
// Publishing the existing desktop exit with release ordering publishes it too.
static struct {
    const char *status;
    unsigned bytes, truncated, error_offset;
    char text[2048];  // QuartzCore's snprintf buffer in build 24A446
} compositor_exit;

// Recognize UTF-8 scalar values and the three ASCII whitespace characters used
// in diagnostics. A binary or malformed payload never becomes log text.
static unsigned compositor_utf8_width(const unsigned char *s, unsigned left)
{
    unsigned first = s[0];
    if (first < 0x80) {
        return (first >= 0x20 && first != 0x7f) ||
               first == '\n' || first == '\r' || first == '\t';
    }
    if (first < 0xc2 || first > 0xf4) return 0;
    unsigned width = first < 0xe0 ? 2 : first < 0xf0 ? 3 : 4;
    for (unsigned i = 1; i < width && i < left; ++i) {
        if ((s[i] & 0xc0) != 0x80) return 0;
    }
    if (left > 1 && ((first == 0xc2 && s[1] < 0xa0) || (first == 0xe0 && s[1] < 0xa0) ||
        (first == 0xed && s[1] >= 0xa0) || (first == 0xf0 && s[1] < 0x90) ||
        (first == 0xf4 && s[1] >= 0x90))) return 0;
    return width;
}

void myron_compositor_exit_payload(const void *payload, unsigned bytes, unsigned kernel_truncated)
{
    enum { capacity = sizeof(compositor_exit.text) };
    const unsigned char *s = (const unsigned char *)payload;
    compositor_exit.bytes = bytes;
    compositor_exit.text[0] = 0;
    compositor_exit.error_offset = 0;
    compositor_exit.truncated = kernel_truncated || bytes > capacity;
    if (!s) {
        compositor_exit.status = "absent";
        return;
    }
    unsigned limit = bytes < capacity ? bytes : capacity;
    unsigned length = 0;
    while (length < limit && s[length]) ++length;
    if (!length) {
        compositor_exit.status = "empty";
        return;
    }
    if (length == limit) compositor_exit.truncated = 1;
    if (length == capacity) --length;  // reserve NUL even for malformed input
    static const char prefix[] = "spec=";
    compositor_exit.status = "unexpected format";
    if (length < sizeof(prefix) - 1) return;
    for (unsigned i = 0; i < sizeof(prefix) - 1; ++i) {
        if (s[i] != (unsigned char)prefix[i]) return;
    }
    unsigned separator = 0;
    for (unsigned i = sizeof(prefix) - 1; i < length;) {
        unsigned width = compositor_utf8_width(s + i, length - i);
        if (!width || (width > length - i && !compositor_exit.truncated)) {
            compositor_exit.status = "invalid text";
            return;
        }
        if (width > length - i) {
            length = i;  // keep all complete characters preceding a clipped scalar
            break;
        }
        if (!separator && s[i] == '\n') separator = i;
        i += width;
    }
    if (!separator && !compositor_exit.truncated) return;
    for (unsigned i = 0; i < length; ++i) {
        unsigned char c = s[i];
        compositor_exit.text[i] = c == '\n' || c == '\r' || c == '\t' ? ' ' : (char)c;
    }
    compositor_exit.text[length] = 0;
    if (separator) {
        compositor_exit.text[separator] = 0;
        compositor_exit.error_offset = separator + 1;
    }
    compositor_exit.status = "text";
}

static void myron_log_compositor_exit(char *out, size_t cap, size_t *at)
{
    if (!compositor_exit.status) return;
    log_number(out, cap, at, "pipeline_payload_bytes=", compositor_exit.bytes);
    log_number(out, cap, at, "pipeline_payload_truncated=", compositor_exit.truncated);
    log_text(out, cap, at, "pipeline_payload_status=");
    log_text(out, cap, at, compositor_exit.status);
    log_text(out, cap, at, "\n");
    if (!compositor_exit.text[0]) return;
    log_text(out, cap, at, "pipeline_spec=");
    log_text(out, cap, at, compositor_exit.text + sizeof("spec=") - 1);
    log_text(out, cap, at, "\n");
    if (compositor_exit.error_offset) {
        log_text(out, cap, at, "pipeline_error=");
        log_text(out, cap, at, compositor_exit.text + compositor_exit.error_offset);
        log_text(out, cap, at, "\n");
    }
}
