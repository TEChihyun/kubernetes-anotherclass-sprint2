package samples;

import java.io.ObjectInputStream;
import java.net.URL;
import java.security.MessageDigest;
import java.sql.Connection;
import java.sql.Statement;
import javax.crypto.Cipher;
import javax.servlet.http.Cookie;
import javax.servlet.http.HttpServletRequest;

/** 스캐너 데모용 의도적 취약 코드. 실제 서비스에 사용 금지. */
public class Login {

    // SSC-A02-004: 하드코딩된 비밀정보 / SSC-A05-002: 기본 비밀번호
    private String password = "admin";
    private String apiKey = "AKIA-EXAMPLE-KEY-1234";

    // SSC-A01-001: 관리자 URL 노출, SSC-A01-002: 권한 체크 없는 매핑
    @RequestMapping("/admin/users")
    public String adminPage(HttpServletRequest request) throws Exception {
        Connection conn = getConnection();

        // SSC-A03-001: SQL Injection (Statement + 문자열 연결)
        Statement stmt = conn.createStatement();
        String query = "SELECT * FROM users WHERE name = '" + request.getParameter("name") + "'";
        stmt.executeQuery(query);

        // SSC-A03-002: OS Command Injection
        Runtime.getRuntime().exec("ping " + request.getParameter("host"));

        // SSC-A02-001: 취약 해시
        MessageDigest md = MessageDigest.getInstance("MD5");

        // SSC-A02-002: ECB 모드
        Cipher cipher = Cipher.getInstance("AES/ECB/PKCS5Padding");

        // SSC-A07-001: 비밀번호 == 비교
        if (password == request.getParameter("pw")) {
            return "ok";
        }

        // SSC-A07-002: 쿠키 Secure 옵션 비활성화
        Cookie session = new Cookie("SESSION", "abc");
        session.setSecure(false);

        // SSC-A08-001: 역직렬화
        ObjectInputStream ois = new ObjectInputStream(request.getInputStream());
        Object obj = ois.readObject();

        // SSC-TC-201: instanceof 없는 다운캐스팅
        String name = (String) obj;

        // SSC-TC-202: 숫자 축소 변환
        double ratio = 3.99;
        int truncated = (int) ratio;

        // SSC-A10-001: 가변 URL 서버측 요청 (SSRF)
        String target = request.getParameter("url");
        URL url = new URL(target);
        url.openConnection();

        // SSC-A09-002: 민감정보 로깅
        System.out.println("login password=" + password);

        try {
            riskyOperation();
        } catch (Exception e) {} // SSC-A09-001: 빈 catch

        return name;
    }

    private Connection getConnection() { return null; }
    private void riskyOperation() {}
}
