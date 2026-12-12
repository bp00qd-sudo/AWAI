#include "awai_core.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int failures;
static int count;
static void check(char *actual, int ok, const char *needle, int line) {
    ++count;
    if (!actual || !strstr(actual, ok ? "\"ok\":true" : "\"ok\":false") ||
        (needle && !strstr(actual, needle))) {
        fprintf(stderr, "line %d expected ok=%d and '%s', got '%s'\n",
                line, ok, needle ? needle : "", actual ? actual : "(null)");
        ++failures;
    }
    awai_free(actual);
}
#define YES(call, text) check((call), 1, (text), __LINE__)
#define NO(call) check((call), 0, NULL, __LINE__)

int main(void) {
    YES(awai_probe_sqlite(), "\"version\":\"3.55.0\"");
    YES(awai_probe_sqlite(), "\"raw_count\":1,\"bigram_count\":2");
    YES(awai_probe_sqlite(), "\"bm25\":-");
    YES(awai_search("math", "函数"), "对称轴");
    YES(awai_search("通用", "光合作用"), "叶绿体");
    YES(awai_search("physics", "牛顿第二定律"), "F=ma");
    YES(awai_search("chemistry", "平衡"), "动态平衡");
    NO(awai_search("math", "光合作用"));
    NO(awai_search("biology", "!!\"* :() "));
    NO(awai_search("biology", "\xf0\x80\xc0"));
    NO(awai_search("not-a-mode", "函数"));
    YES(awai_solve("math", "x²-5x+6=0"), "x=2 或 3");
    YES(awai_solve("数学", "解方程：（x+1）²＝0"), "重根 x=-1");
    YES(awai_solve("math", "2x+6=10"), "x=2");
    YES(awai_solve("math", "x^2+1=0"), "没有实数根");
    YES(awai_solve("math", "x+x=x+x"), "任意实数");
    YES(awai_solve("general", "3×(4+2)÷2"), "结果为 9");
    YES(awai_solve("general", "-3^2"), "结果为 -9");
    YES(awai_solve("math", "等差数列：a1=2,d=3,n=5"), "前 5 项和为 40");
    YES(awai_solve("math", "等比:a1=3,q=2,n=4"), "前 4 项和为 45");
    YES(awai_solve("math", "等比:a1=3,q=1,n=4"), "前 4 项和为 12");
    YES(awai_solve("math", "等比:a1=3,q=-2,n=4"), "前 4 项和为 -15");
    YES(awai_solve("math", "sin(30°)+cos(π/3)"), "结果为 1");
    YES(awai_solve("math", "tan(45度)"), "结果为 1");
    YES(awai_solve("math", "sin(π)"), "结果为 0");
    NO(awai_solve("math", "等差:a1=3,d=2,n=2.5"));
    NO(awai_solve("math", "等比:a1=3,q=0,n=2"));
    NO(awai_solve("math", "tan(90°)"));
    NO(awai_solve("math", "4/0"));
    NO(awai_solve("math", "x^3-1=0"));
    NO(awai_solve("math", "x^2+1=0 垃圾"));
    NO(awai_solve("math", "(((3)"));
    NO(awai_solve("math", "(4+1)^9999"));
    YES(awai_solve("物理", "牛顿第二定律：m=2，a=3"), "6 N");
    YES(awai_solve("physics", "m=2,F=3,a=?"), "1.5 m/s²");
    YES(awai_solve("physics", "I=2,R=3"), "6 V");
    YES(awai_solve("physics", "动能:m=3,v=4"), "24 J");
    YES(awai_solve("physics", "v0=1,a=2,t=3"), "7 m/s");
    YES(awai_solve("physics", "U=12.0,R=0.6666666666666666,I=?"), "18 A");
    YES(awai_solve("physics", "m=2,a=3,F=?"), "6 N");
    YES(awai_solve("physics", "串联:R1=2,R2=4,U=12"), "总电流 I=U/R=2 A");
    YES(awai_solve("physics", "并联:R1=3,R2=6,U=12"), "总电流 I=U/R=6 A");
    YES(awai_solve("physics", "并联:R1=3,R2=6"), "总电阻 R=2 Ω");
    NO(awai_solve("physics", "串联:R1=0,R2=6,U=12"));
    NO(awai_solve("physics", "m=0,a=2"));
    NO(awai_solve("physics", "m=2,a=2,a=3"));
    NO(awai_solve("physics", "m=2,a=3,求U"));
    YES(awai_solve("化学", "配平：Fe+O2=Fe2O3"), "4Fe + 3O2 → 2Fe2O3");
    YES(awai_solve("chemistry", "C2H6+O2->CO2+H2O"), "2C2H6 + 7O2 → 4CO2 + 6H2O");
    YES(awai_solve("chemistry", "Al+H2SO4=Al2(SO4)3+H2"), "2Al + 3H2SO4 → Al2(SO4)3 + 3H2");
    YES(awai_solve("chemistry", "摩尔质量：Al2(SO4)3"), "=342 g/mol");
    YES(awai_solve("chemistry", "摩尔质量:NaCl"), "=58.5 g/mol");
    NO(awai_solve("chemistry", "摩尔质量:Xx2"));
    NO(awai_solve("chemistry", "摩尔质量:NaCl+H2O"));
    NO(awai_solve("chemistry", "H2=H2O"));
    NO(awai_solve("chemistry", "Xx2+O2=Xx2O"));
    NO(awai_solve("chemistry", "C+O2=CO+CO2"));
    NO(awai_solve("chemistry", "Ca(OH+HCl=CaCl2+H2O"));
    NO(awai_solve("chemistry", "C0=C0"));
    NO(awai_solve("chemistry", "C999999=C"));
    YES(awai_solve("生物", "Aa×Aa"), "Aa 50%");
    YES(awai_solve("biology", "AAxaa"), "Aa 100%");
    NO(awai_solve("biology", "Aa*Bb"));
    NO(awai_solve("general", "这是一句自然语言"));
    NO(awai_solve(NULL, "1"));
    NO(awai_solve("math", NULL));
    awai_free(NULL);
    printf("%d checks, %d failures\n", count, failures);
    return failures ? EXIT_FAILURE : EXIT_SUCCESS;
}
