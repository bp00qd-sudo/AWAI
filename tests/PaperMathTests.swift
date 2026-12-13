import Foundation

@main
struct PaperMathTests {
    static func main() {
        let common = [
            ("X^3 和 x^{3}，x³", "X三次方 和 x三次方，x三次方"),
            ("f'(x)=4x^3+2*x", "f′(x)=4x三次方+2×x"),
            ("x^2+y²=z**2", "x平方+y平方=z平方"),
            ("(x+1)^12，x^(-3)，x^{n+1}", "(x+1)十二次方，x负三次方，x的（n+1）次方"),
            ("2^10=1024，10⁻¹⁴", "2的十次方=1024，10的负十四次方"),
            ("6.02e23，2.5E-3", "6.02×10的二十三次方，2.5×10的负三次方"),
            ("10^(-4) 和 x^(1/2)", "10的负四次方 和 根号（x）"),
            (#"\frac{\sqrt{x^2+1}}{2}"#, "（根号（x平方+1））÷（2）"),
            (#"\frac12 \times \sqrt2"#, "二分之一 × 根号2"),
            (#"\sin^2 x + \cos^{2} x=1"#, "(sin x)平方 + (cos x)平方=1"),
            (#"\sum_{i=1}^{n} a_i"#, "∑（从i=1到n） aᵢ"),
            (#"\int_0^1 x^2 dx"#, "∫（从0到1） x平方 dx"),
            (#"\lim_{x\to 0} f(x)"#, "极限（x→ 0） f(x)"),
            (#"x\in\mathbb{R}，\binom{5}{2}=10"#, "x∈ℝ，组合数（5选2）=10"),
            (#"\begin{cases}x+y&=3\\x-y&=1\end{cases}"#, "x+y=3\nx-y=1"),
            ("水为H2O，CO2是二氧化碳", "水为H₂O，CO₂是二氧化碳"),
            ("v_0^2=2gh，a_{n+1}", "v₀平方=2gh，aₙ₊₁"),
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
            ("Al2(SO4)3，Ca(OH)2","Al₂(SO₄)₃，Ca(OH)₂"),
            (#"\mathrm{Fe}^{3+} + SO_{4}^{2-}"#, "Fe³⁺ + SO₄²⁻"),
            (#"CO2\uparrow H2O(l)"#, "CO₂↑ H₂O(l)")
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
