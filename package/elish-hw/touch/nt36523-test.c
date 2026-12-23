#include "NvtProtocol.h"
#include <assert.h>
#include <stdio.h>

static void test_points(void)
{
    struct nvt_fw_info info = {.abs_x_max = 1600, .abs_y_max = 2560};
    struct nvt_point points[10] = {0};
    uint8_t data[NVT_POINT_CHECKSUM_LEN] = {
        0x09, 0x64, 0xa0, 0x00, 4, 20, // id 1 at 1600, 2560
        0x12, 0x32, 0x68, 0x7d, 3, 11, // id 2 at 807, 1677
        0x0a, 0x32, 0x68, 0x7d, 3, 11, // duplicate id
        0x19, 0x64, 0xa0, 0x10, 4, 20, // x exceeds the reported range
    };
    for (unsigned i = 0; i < NVT_POINT_CHECKSUM_LEN - 1; ++i)
        data[NVT_POINT_CHECKSUM_LEN - 1] -= data[i];
    assert(nvt_points_checksum_ok(data));
    assert(nvt_parse_points_nt36523(data, &info, points, 10) == 2);
    assert(points[0].id == 1 && points[0].x == 1600 && points[0].y == 2560);
    assert(points[1].id == 2 && points[1].x == 807 && points[1].y == 1677);
    assert(nvt_parse_points_nt36523(data, &info, points, 1) == 1);
    data[0] ^= 1;
    assert(!nvt_points_checksum_ok(data));
}

int main(int argc, char **argv)
{
    static uint8_t image[0x30000];
    struct nvt_fw firmware;

    assert(argc == 2);
    FILE *file = fopen(argv[1], "rb");
    assert(file);
    assert(fread(image, 1, sizeof(image), file) == sizeof(image));
    assert(fgetc(file) == EOF);
    fclose(file);
    assert(nvt_fw_parse_nt36523(&firmware, image, sizeof(image)) == 0);
    assert(firmware.count == 16 && firmware.cascade_2nd_header == 1);
    assert(firmware.part[0].crc == ((uint32_t)image[0x18] | (uint32_t)image[0x19] << 8 |
                                    (uint32_t)image[0x1a] << 16 | (uint32_t)image[0x1b] << 24));
    image[sizeof(image) - 1] ^= 1;
    assert(nvt_fw_parse_nt36523(&firmware, image, sizeof(image)) == NVT_ERR_FW);
    test_points();
    puts("PASS: stock NT36523 firmware and elish point reports");
    return 0;
}
