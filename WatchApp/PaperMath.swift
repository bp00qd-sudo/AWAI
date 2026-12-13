import Foundation

/// Presentation only. Prompts, solver arguments, checksums and scoring keep their original text.
enum PaperMath {
    private struct Rule {
        let regex: NSRegularExpression
        let render: ([String]) -> String

        init(_ pattern: String, _ render: @escaping ([String]) -> String) {
            regex = try! NSRegularExpression(pattern: pattern)
            self.render = render
        }

        func apply(_ value: String) -> String {
            let source = value as NSString
            let matches = regex.matches(in:value, range:NSRange(location:0,length:source.length))
            if matches.isEmpty { return value }
            let result = NSMutableString(string:value)
            for match in matches.reversed() {
                let groups = (0..<match.numberOfRanges).map { i -> String in
                    let r = match.range(at:i)
                    return r.location == NSNotFound ? "" : source.substring(with:r)
                }
                result.replaceCharacters(in:match.range, with:render(groups))
            }
            return result as String
        }
    }

    private static let digits = Array("零一二三四五六七八九")
    private static let sub = Dictionary(uniqueKeysWithValues:zip("0123456789+-=()aehijklmnoprstuvx", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ"))
    private static let sup = Dictionary(uniqueKeysWithValues:zip("0123456789+-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻"))
    private static let down = Dictionary(uniqueKeysWithValues:zip("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻", "0123456789+-"))

    private static func number(_ s: String) -> String {
        guard let n = Int(s), (0...99).contains(n) else { return s }
        if n < 10 { return String(digits[n]) }
        let tens = n < 20 ? "" : String(digits[n/10])
        return tens + "十" + (n % 10 == 0 ? "" : String(digits[n%10]))
    }

    private static func power(_ raw: String) -> String {
        let exp = raw.replacingOccurrences(of:"−",with:"-").trimmingCharacters(in:.whitespaces)
        if exp == "2" { return "平方" }
        if exp == "°" || exp == "∘" { return "°" }
        if let n = Int(exp) {
            return (n < 0 ? "负" : "") + number(String(n.magnitude)) + "次方"
        }
        if exp.count == 1 { return "的" + exp + "次方" }
        return "的（" + exp + "）次方"
    }

    private static func index(_ value: String) -> String {
        if value.allSatisfy({ sub[$0] != nil }) { return String(value.map { sub[$0]! }) }
        return "₍" + value + "₎"
    }

    private static func fraction(_ a: String, _ b: String) -> String {
        if let numerator = Int(a), let denominator = Int(b), (0...99).contains(numerator),
           (1...99).contains(denominator) {
            return number(b) + "分之" + number(a)
        }
        return "（" + a + "）÷（" + b + "）"
    }

    private static let commands: [String:String] = [
        "times":"×","div":"÷","cdot":"·","pm":"±","mp":"∓","le":"≤","leq":"≤","ge":"≥","geq":"≥",
        "neq":"≠","ne":"≠","approx":"≈","equiv":"≡","propto":"∝","infty":"∞","pi":"π","alpha":"α",
        "beta":"β","gamma":"γ","delta":"δ","Delta":"Δ","theta":"θ","lambda":"λ","mu":"μ","rho":"ρ",
        "sigma":"σ","phi":"φ","varphi":"φ","omega":"ω","Omega":"Ω","epsilon":"ε","eta":"η","tau":"τ",
        "rightarrow":"→","to":"→","Rightarrow":"⇒","longrightarrow":"⟶","leftrightarrow":"↔",
        "rightleftharpoons":"⇌","iff":"⇔","therefore":"∴","because":"∵","angle":"∠","perp":"⊥",
        "parallel":"∥","triangle":"△","circ":"°","degree":"°","in":"∈","notin":"∉","subseteq":"⊆",
        "subset":"⊂","cup":"∪","cap":"∩","emptyset":"∅","varnothing":"∅","forall":"∀","exists":"∃",
        "sin":"sin","cos":"cos","tan":"tan","cot":"cot","arcsin":"arcsin","arccos":"arccos",
        "ln":"ln","log":"log","lg":"lg","lim":"lim","sum":"∑","prod":"∏","int":"∫","partial":"∂",
        "left":"","right":"","quad":" ","qquad":"  ","ldots":"…","cdots":"…","prime":"′",
        "lvert":"|","rvert":"|","langle":"〈","rangle":"〉","approximate":"≈","colon":"∶"
    ]
    private static let tex = Rule(#"\\([A-Za-z]+)"#) { commands[$0[1]] ?? $0[0] }
    private static let groups: [Rule] = [
        Rule(#"\\(?:text|mathrm|mathbf|mathit|operatorname|boxed|ce|textnormal)\s*\{([^{}]*)\}"#) { $0[1] },
        Rule(#"\\(?:dfrac|tfrac|frac)\s*\{([^{}]+)\}\s*\{([^{}]+)\}"#) { fraction($0[1],$0[2]) },
        Rule(#"\\sqrt(?:\[([^\]]+)\])?\s*\{([^{}]+)\}"#) {
            let prefix = $0[1].isEmpty || $0[1] == "2" ? "根号" : number($0[1]) + "次根号"
            return prefix + "（" + $0[2] + "）"
        },
        Rule(#"\\(vec|overrightarrow|overline)\{([^{}]+)\}"#) { ($0[1] == "overline" ? "上划线" : "向量") + $0[2] },
        Rule(#"_\{([^{}]+)\}"#) { index($0[1]) }
    ]
    private static let charge = Rule(#"([A-Z][a-z]?|[₀-₉])\^(?:\{(\d*[+-])\}|(\d*[+-])(?=$|[\s，。＋+=→⇌]))"#) {
        $0[1] + String(($0[2]+$0[3]).map { sup[$0] ?? $0 })
    }
    private static let chemical = Rule(#"(?<![a-z])([A-Z][a-z]?|\))(\d+)(?![a-z0-9.])"#) { $0[1] + index($0[2]) }
    private static let unitPower = Rule(#"(?<![A-Za-z])(?:cm|mm|km|dm|m|s|mol)\^(?:\{([-−]?[23])\}|([-−]?[23]))(?![A-Za-z0-9])"#) {
        let unit = $0[0].prefix { $0 != "^" }
        return String(unit) + String(($0[1]+$0[2]).map { sup[$0] ?? "⁻" })
    }
    private static let exponent = Rule(#"(?<=[a-zA-Z0-9α-ωΑ-Ω₀-₉ₐ-ₜ)\]）π])\s*(?:\^|\*\*)\s*(?:\{([^{}]+)\}|\(([^()]+)\)|([+−-]?[0-9]+(?:\.[0-9]+)?|[a-zA-Zα-ωΑ-Ω°]))"#) {
        power($0[1]+$0[2]+$0[3])
    }
    private static let superscript = Rule(#"(?<=[a-zA-Z0-9α-ωΑ-Ω₀-₉)\]）])([⁻⁺]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)(?![⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺])"#) {
        power(String($0[1].map { down[$0] ?? $0 }))
    }
    private static let unitExponent = Rule(#"(?<![a-zA-Z])(cm|km|mm|dm|m|s|mol)([⁻]?[²³])(?![a-zA-Z⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻])"#) {
        // Temporarily expand a unit's superscript so it can't be read as an algebraic power.
        $0[1] + "⟦" + $0[2] + "⟧"
    }
    private static let unmask = Rule(#"⟦(⁻?[²³])⟧"#) { $0[1] }
    private static let rules: [Rule] = [
        Rule(#"(?<![A-Za-z0-9_])([a-zA-Zα-ωΑ-Ω]|log|lim|sin|cos|tan|[∑∫])_([0-9]+|[a-z])(?![a-z_])"#) { $0[1]+index($0[2]) },
        Rule(#"(?<![a-zA-Z0-9.])(\d+(?:\.\d+)?)[eE]([+\-−]?\d+)(?![a-zA-Z0-9.])"#) { $0[1] + "×10" + power($0[2]) },
        Rule(#"(?<![A-Za-z])(?:\\?sqrt|√)\s*\("#) { _ in "根号(" },
        Rule(#"(?<![a-zA-Z])pi(?![a-zA-Z])"#) { _ in "π" },
        Rule(#"(?<=[\w)）₀-₉])([ \t]*)\*([ \t]*)(?=[\w(（−-])"#) { $0[1]+"×"+$0[2] },
        Rule(#"(?<![a-zA-Z0-9./])([0-9]{1,2})/([0-9]{1,2})(?![a-zA-Z0-9./])"#) { fraction($0[1],$0[2]) },
        Rule(#"([a-zA-Z])'(?=\()"#) { $0[1]+"′" }
    ]
    private static let symbols = [
        ("<=>","⇔"),("<->","↔"),("=>","⇒"),("->","→"),("<=","≤"),(">=","≥"),("!=","≠"),
        ("~=","≈"),("+/-","±"),("\\(",""),("\\)",""),("\\[",""),("\\]",""),("\\,"," "),
        ("\\;"," "),("\\!",""),("\\%","%"),("\\ "," ")
    ]
    private static let delimiters = Rule(#"\${1,2}([^$\n]+)\${1,2}"#) { $0[1] }
    private static let strong = Rule(#"(?<![\w)])\*\*([^\n*]+)\*\*"#) { $0[1] }
    private static let protected = try! NSRegularExpression(pattern:#"(?s)\x60{3}.*?(?:\x60{3}|$)|https?://[^\s，。！？]+"#)

    private static func formula(_ input: String, chemistry: Bool) -> String {
        var s = strong.apply(delimiters.apply(input))
        for (key,value) in symbols where s.contains(key) { s = s.replacingOccurrences(of:key,with:value) }
        if s.contains("\\") { s = tex.apply(s) }
        if chemistry {
            s = chemical.apply(s)
            if s.contains("^") { s = charge.apply(s) }
        }
        for _ in 0..<8 {
            let before = s
            if s.contains("{") { for rule in groups { s = rule.apply(s) } }
            if s.contains("^") || s.contains("**") { s = exponent.apply(unitPower.apply(s)) }
            if s == before || !s.contains("{") { break }
        }
        s = unmask.apply(superscript.apply(unitExponent.apply(s)))
        for rule in rules { s = rule.apply(s) }
        return s
    }

    static func display(_ input: String, chemistry: Bool = false) -> String {
        let source = input as NSString
        let spans = protected.matches(in:input,range:NSRange(location:0,length:source.length))
        var start = 0, result = ""
        for match in spans {
            let r = match.range
            result += formula(source.substring(with:NSRange(location:start,length:r.location-start)), chemistry:chemistry)
            result += source.substring(with:r)
            start = NSMaxRange(r)
        }
        return result + formula(source.substring(from:start), chemistry:chemistry)
    }
}
