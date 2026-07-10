/* 스캐너 데모용 의도적 취약 코드. 실제 서비스에 사용 금지. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

void handle_input(const char *user_input) {
    char buf[16];

    /* SSC-A04-002: 경계 검사 없는 복사 */
    strcpy(buf, user_input);
    gets(buf);

    /* SSC-A03-002: OS Command Injection */
    char cmd[64];
    sprintf(cmd, "ping %s", user_input); /* SSC-A03-001 유사: sprintf 조립 */
    system(cmd);

    /* SSC-TC-101: 축소 변환 (int -> char) */
    int a = 300;
    char b = a;

    /* SSC-TC-102: size_t -> int 절단 */
    int len = strlen(user_input);

    /* SSC-TC-103: 음수의 unsigned 변환 */
    unsigned int count = -1;
    size_t size = -1;

    /* SSC-TC-104: 포인터 타입 캐스트 */
    void *raw = buf;
    int *numbers = (int *)raw;

    printf("len=%d count=%u\n", len, count);
}
