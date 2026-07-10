// 스캐너 데모용 의도적 취약 코드. 실제 서비스에 사용 금지.
#include <cstring>
#include <string>
#include <vector>

struct Packet { int header; };

void convert(std::vector<int> &values, const char *data) {
    // SSC-TC-102: size() -> int 절단
    int count = values.size();

    // SSC-TC-105: reinterpret_cast
    const Packet *pkt = reinterpret_cast<const Packet *>(data);

    // SSC-TC-106: C 스타일 캐스트
    double ratio = 3.99;
    int truncated = (int)ratio;

    // SSC-TC-101: 축소 변환
    short small = count;

    (void)pkt; (void)truncated; (void)small;
}
