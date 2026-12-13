import Foundation

@main
struct PaperMathTests {
    static func main() {
        let common = [
            ("X^3 和 x^{3}，x³", "X三次方 和 x三次方，x三次方"),
            ("f'(x)=4x^3+2*x", "f′(x)=4x三次方+2×x"),
            ("x^2+y²=z**2", "x平方+y平方=z平方"),
            ("(x+1)^12，x^(-3)，x^{n+1}", "(x+1)十二次方，x负三次方，x的（n+1）次方"),
            ("2^10=1024，10⁻¹⁴", "2十次方=1024，10负十四次方"),
            ("6.02e23，2.5E-3", "6.02×10二十三次方，2.5×10负三次方"),
            (#"\(x_1 \leq x_{12}\)"#, "x₁ ≤ x₁₂"),
            (#"$a_n\neq 0,\quad \alpha+\beta=\pi$"#, "aₙ≠ 0,  α+β=π"),
            (#"\frac{1}{2} 和 \dfrac{a+b}{c}"#, "二分之一 和 （a+b）÷（c）"),
            (#"\boxed{\sqrt{x^{2}+y^2}}"#, "根号（x平方+y平方）"),
            (#"\sqrt[3]{8}=2，\vec{AB}\perp CD"#, "三次根号（8）=2，向量AB⊥ CD"),
            ("概率为1/4，Aa*Aa", "概率为四分之一，Aa×Aa"),
            ("3<=x<=5, x!=4", "3≤x≤5, x≠4"),
            ("9.8 m/s^2，2cm³，3 m²，4 m/s²", "9.8 m/s²，2cm³，3 m²，4 m/s²"),
            ("Fe³⁺、SO₄²⁻、H⁺、m/s²", "Fe³⁺、SO₄²⁻、H⁺、m/s²"),
            ("R1、R2、2026/12/13", "R1、R2、2026/12/13"),
            ("求解中 x^", "求解中 x^"),
            ("https://example.org/x^3 x^3", "https://example.org/x^3 x三次方"),
            ("**结论** 2*3=6", "结论 2×3=6"),
            ("🧮 x^3 + x^3", "🧮 x三次方 + x三次方")
        ]
        let chemistry = [
            ("2H2+O2->2H2O", "2H₂+O₂→2H₂O"),
            ("Fe^{3+} + SO4^2-", "Fe³⁺ + SO₄²⁻"),
            ("Al2(SO4)3，Ca(OH)2","Al₂(SO₄)₃，Ca(OH)₂")
        ]
        var failures = 0
        for (items, chem) in [(common,false), (chemistry,true)] {
            for (input, expected) in items {
                let shown = PaperMath.display(input, chemistry:chem)
                if shown != expected {
                    print("FAIL [\(input)] -> [\(shown)] expected [\(expected)]")
                    failures += 1
                }
            }
        }
        if failures != 0 { exit(1) }
        print("PaperMath passed \(common.count + chemistry.count) checks")
    }
}
