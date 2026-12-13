import SwiftUI
import Foundation

struct QuestionDocument: Codable {
    var mode: String
    var question: String
    var diagram: String
    var values: [String:String]
}

struct CrownNumberRow: View {
    let title: String
    let unit: String
    @Binding var value: Double
    let range: ClosedRange<Double>
    let step: Double
    @FocusState private var focused: Bool

    private func clamp(_ v: Double) -> Double {
        let snapped = (v / step).rounded() * step
        return min(range.upperBound, max(range.lowerBound, snapped))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            HStack {
                Text(title).font(.caption2)
                Spacer()
                Text(String(format: "%.6g%@", value, unit.isEmpty ? "" : " " + unit))
                    .font(.body.monospacedDigit())
                    .foregroundStyle(focused ? .mint : .primary)
            }
            HStack(spacing: 6) {
                Button("−") { value = clamp(value - step) }.buttonStyle(.bordered)
                Button("+") { value = clamp(value + step) }.buttonStyle(.bordered)
            }
        }
        .focusable(true)
        .focused($focused)
        .digitalCrownRotation($value, from: range.lowerBound, through: range.upperBound,
                              by: step, sensitivity: .medium, isContinuous: false,
                              isHapticFeedbackEnabled: true)
    }
}

struct StudyTools: View {
    private let subjects = ["数学","物理","化学","生物","通用"]
    private let modes = ["math","physics","chemistry","biology","general"]
    private let samples = [
        "x^2-5x+6=0",
        "节点:E1=12,R1=2,E2=6,R2=3,R3=6",
        "Fe²⁺+MnO4⁻+H⁺=Fe³⁺+Mn²⁺+H2O",
        "AaBb×AaBb",
        "sqrt(16)+lg(100)"
    ]
    private let chapters: [[String]] = [
        ["全部","函数与导数","数列与不等式","三角与向量","解析几何","立体几何","概率统计","复数与集合"],
        ["全部","力学与运动","能量与动量","电场与电路","磁场与电磁感应","热学与光学","振动波与近代物理","物理实验"],
        ["全部","计量与离子反应","氧化还原与电化学","反应热与化学平衡","水溶液离子平衡","物质结构与周期律","元素化合物","有机化学","化学实验"],
        ["全部","分子与细胞","细胞代谢","遗传与进化","稳态与调节","种群与生态","生物技术与实验"],
        ["全部"]
    ]
    @AppStorage("toolSubject") private var index = 0
    @State private var chapterIndex = 0
    @State private var prompt = ""
    @State private var answer = ""
    var body: some View {
        List {
            Picker("模式", selection:$index) {
                ForEach(0..<5,id:\.self) { n in Text(subjects[n]).tag(n) }
            }.onChange(of:index) { _, _ in prompt=""; answer=""; chapterIndex=0 }
            if index < 4 {
                NavigationLink("录入题图") { FigureList(mode:modes[index]) }
            }
            if index == 0 {
                NavigationLink("二次方程（表冠）") { QuadraticForm() }
            } else if index == 1 {
                NavigationLink("直流电路（表冠）") { CircuitForm() }
                NavigationLink("水平受力（表冠）") { ForceForm() }
            } else if index == 2 {
                NavigationLink("化学反应与平衡") { ChemistryForm() }
            } else if index == 3 {
                NavigationLink("遗传与实验数据") { BioDataForm() }
            }
            Section("题目与知识检索") {
                if chapters[index].count > 1 {
                    Picker("章节过滤", selection:$chapterIndex) {
                        ForEach(chapters[index].indices, id:\.self) { c in
                            Text(chapters[index][c]).tag(c)
                        }
                    }
                }
                TextField("输入条件或关键词",text:$prompt)
                Button("例  " + PaperMath.display(samples[index], chemistry:index == 2)) {
                    prompt=samples[index]; answer=""
                }.font(.caption2)
                NavigationLink("符号键盘") { SymbolPad(text:$prompt) }
                Button("求解") { calculate(false) }.disabled(prompt.isEmpty)
                Button("查知识点") { calculate(true) }.disabled(prompt.isEmpty)
            }
            if !answer.isEmpty {
                Text(PaperMath.display(answer, chemistry:index == 2)).foregroundStyle(.mint)
            }
        }.navigationTitle("学科工具")
    }
    private func calculate(_ search:Bool) {
        let target: String
        if search && chapterIndex > 0 && chapterIndex < chapters[index].count {
            target = modes[index] + "/" + chapters[index][chapterIndex]
        } else {
            target = modes[index]
        }
        let result = search ? Lab.decode(awai_search(target,prompt)) : Lab.decode(awai_solve(modes[index],prompt))
        if let value = result["answer"] as? String, !value.isEmpty { answer=value }
        else { answer = search ? "当前词库或章节未命中" : "请检查参数格式，或用离线问答。" }
    }
}

struct SymbolPad: View {
    @Binding var text: String
    let keys = [
        "7","8","9","÷",
        "4","5","6","×",
        "1","2","3","−",
        "0",".","=","+",
        "x","y","z","^",
        "²","³","(",")",
        ",",";",":","?",
        "√","π","°","→",
        "θ","μ","·","⁺"
    ]
    var body: some View {
        ScrollView {
            Text(text.isEmpty ? "输入算式" : PaperMath.display(text)).font(.body.monospacedDigit())
            LazyVGrid(columns:Array(repeating:GridItem(.flexible(),spacing:3),count:4),spacing:3) {
                ForEach(keys,id:\.self) { key in
                    Button(key) { text.append(contentsOf:key) }.buttonStyle(.bordered)
                }
            }
            HStack {
                Button("退格") { if !text.isEmpty { text.removeLast() } }
                Button("清空", role:.destructive) { text = "" }
            }
        }.navigationTitle("符号")
    }
}

private func solved(_ subject:String, _ question:String) -> String {
    let json=Lab.decode(awai_solve(subject,question))
    if let text=json["answer"] as? String, !text.isEmpty { return text }
    return "请核对输入条件"
}

struct CircuitForm: View {
    @State private var parallel = true
    @State private var voltage = 12.0
    @State private var r1 = 6.0
    @State private var r2 = 3.0
    @State private var result = ""
    private var query: String {
        let mode = parallel ? "并联" : "串联"
        return String(format:"%@:R1=%.6g,R2=%.6g,U=%.6g", mode, r1, r2, voltage)
    }
    private var doc: QuestionDocument {
        QuestionDocument(mode:"physics", question:query, diagram:parallel ? "parallel" : "series",
            values:["U":String(format:"%.6g",voltage),"R1":String(format:"%.6g",r1),"R2":String(format:"%.6g",r2)])
    }
    var body: some View {
        Form {
            Toggle("并联",isOn:$parallel)
            CircuitDiagram(parallel:parallel)
            Text("点选下方数值后可旋转数码表冠调参").font(.caption2).foregroundStyle(.secondary)
            CrownNumberRow(title:"电压 U", unit:"V", value:$voltage, range:1...240, step:1)
            CrownNumberRow(title:"电阻 R₁", unit:"Ω", value:$r1, range:0.5...200, step:0.5)
            CrownNumberRow(title:"电阻 R₂", unit:"Ω", value:$r2, range:0.5...200, step:0.5)
            Button("求总电阻与电流") { result = solved(doc.mode, doc.question) }
            if !result.isEmpty {
                Text(PaperMath.display(result)).foregroundStyle(.mint)
            }
            #if AWAI_ENGINE
            NavigationLink("转入离线问答") { ChatView(draft:doc) }
            #endif
        }.navigationTitle(parallel ? "并联":"串联")
        .onChange(of:[voltage,r1,r2]) { _,_ in result="" }
        .onChange(of:parallel) { _,_ in result="" }
    }
}

struct CircuitDiagram: View {
    let parallel: Bool
    var body: some View {
        Canvas { gc, size in
            let w=size.width
            let style = GraphicsContext.Shading.color(.mint)
            func wire(_ points:[CGPoint]) {
                var p=Path(); p.addLines(points); gc.stroke(p,with:style,lineWidth:1.5)
            }
            func part(_ x:CGFloat,_ y:CGFloat,_ name:String) {
                let r=CGRect(x:x-19,y:y-8,width:38,height:16)
                gc.stroke(Path(r),with:style,lineWidth:1.5)
                gc.draw(Text(name).font(.caption2),at:CGPoint(x:x,y:y))
            }
            let m=w/2
            let low:CGFloat=parallel ? 40:16
            wire([CGPoint(x:m-4,y:63),CGPoint(x:6,y:63),CGPoint(x:6,y:16)])
            wire([CGPoint(x:m+4,y:63),CGPoint(x:w-6,y:63),CGPoint(x:w-6,y:16)])
            wire([CGPoint(x:m-4,y:53),CGPoint(x:m-4,y:73)])
            wire([CGPoint(x:m+4,y:58),CGPoint(x:m+4,y:68)])
            let x:CGFloat = parallel ? m : w*0.28
            let y:CGFloat = parallel ? m : w*0.72
            wire([CGPoint(x:6,y:16),CGPoint(x:x-19,y:16)])
            part(x,16,"R₁"); part(y,low,"R₂")
            wire([CGPoint(x:y+19,y:low),CGPoint(x:w-6,y:low)])
            if parallel {
                wire([CGPoint(x:x+19,y:16),CGPoint(x:w-6,y:16)])
                wire([CGPoint(x:6,y:40),CGPoint(x:y-19,y:40)])
            } else { wire([CGPoint(x:x+19,y:16),CGPoint(x:y-19,y:16)]) }
        }.frame(height:76).accessibilityLabel(parallel ? "两个电阻并联接电源":"两个电阻串联接电源")
    }
}

struct ForceForm: View {
    @State private var mass = 2.0
    @State private var acceleration = 3.0
    @State private var result = ""
    private var query: String { String(format:"m=%.6g,a=%.6g,F=?", mass, acceleration) }
    private var doc: QuestionDocument {
        QuestionDocument(mode:"physics", question:query, diagram:"force",
            values:["m":String(format:"%.6g",mass),"a":String(format:"%.6g",acceleration)])
    }
    var body: some View {
        Form {
            Text("＋方向 →\n▔▔ ▣ → a\n────────").foregroundStyle(.mint)
            CrownNumberRow(title:"质量 m", unit:"kg", value:$mass, range:0.5...200, step:0.5)
            CrownNumberRow(title:"加速度 a", unit:"m/s²", value:$acceleration, range:-50...50, step:0.5)
            Button("求合力") { result = solved("physics", query) }
            if !result.isEmpty { Text(PaperMath.display(result)).foregroundStyle(.mint) }
            #if AWAI_ENGINE
            NavigationLink("转入离线问答") { ChatView(draft:doc) }
            #endif
        }.navigationTitle("水平受力").onChange(of:[mass,acceleration]) { _,_ in result="" }
    }
}

struct QuadraticForm: View {
    @State private var a = 1.0
    @State private var b = -5.0
    @State private var c = 6.0
    @State private var result = ""
    private var equation: String {
        let sa = String(format:"%.6g", a)
        let sb = String(format:"%.6g", b)
        let sc = String(format:"%.6g", c)
        return "\(sa)*x^2" + (sb.hasPrefix("-") ? "" : "+") + sb + "*x" +
               (sc.hasPrefix("-") ? "" : "+") + sc + "=0"
    }
    private var doc: QuestionDocument {
        QuestionDocument(mode:"math", question:"解方程：" + equation, diagram:"quadratic",
            values:["a":String(format:"%.6g",a),"b":String(format:"%.6g",b),"c":String(format:"%.6g",c)])
    }
    var body: some View {
        Form {
            Text("ax平方 + bx + c = 0")
            CrownNumberRow(title:"系数 a", unit:"", value:$a, range:-20...20, step:0.5)
            CrownNumberRow(title:"系数 b", unit:"", value:$b, range:-50...50, step:0.5)
            CrownNumberRow(title:"系数 c", unit:"", value:$c, range:-50...50, step:0.5)
            Button("求实根") { result = solved("math", equation) }
            if !result.isEmpty { Text(PaperMath.display(result)).foregroundStyle(.mint) }
            #if AWAI_ENGINE
            NavigationLink("转入离线问答") { ChatView(draft:doc) }
            #endif
        }.navigationTitle("二次方程").onChange(of:[a,b,c]) { _,_ in result="" }
    }
}

struct ChemistryForm: View {
    @State private var kind = 0
    @State private var reaction = "Fe²⁺+MnO4⁻+H⁺=Fe³⁺+Mn²⁺+H2O"
    @State private var initA = 2.0
    @State private var initB = 1.0
    @State private var deltaX = 0.5
    @State private var c1 = 0.4
    @State private var v1 = 25.0
    @State private var v2 = 100.0
    @State private var result = ""

    private var query: String {
        switch kind {
        case 0: return "配平:" + reaction
        case 1: return String(format:"平衡:A=%.6g,B=%.6g,x=%.6g,a=1,b=1,c=2", initA, initB, deltaX)
        default: return String(format:"稀释:c1=%.6g,V1=%.6g,V2=%.6g", c1, v1, v2)
        }
    }
    private var doc: QuestionDocument {
        QuestionDocument(mode:"chemistry", question:query, diagram:"chemistry", values:["input":query])
    }

    var body: some View {
        Form {
            Picker("类型", selection:$kind) {
                Text("反应配平").tag(0)
                Text("化学平衡").tag(1)
                Text("溶液稀释").tag(2)
            }
            if kind == 0 {
                TextField("化学或离子方程式", text:$reaction)
                Button("例：氧化还原离子式") { reaction = "Fe²⁺+MnO4⁻+H⁺=Fe³⁺+Mn²⁺+H2O" }.font(.caption2)
                Button("例：铁与氧气") { reaction = "Fe+O2=Fe2O3" }.font(.caption2)
            } else if kind == 1 {
                Text("A + B ⇌ 2C（V=1 L）").font(.caption2)
                CrownNumberRow(title:"起始 A", unit:"mol", value:$initA, range:0.5...20, step:0.5)
                CrownNumberRow(title:"起始 B", unit:"mol", value:$initB, range:0.5...20, step:0.5)
                CrownNumberRow(title:"转化量 x", unit:"mol", value:$deltaX, range:0.1...10, step:0.1)
            } else {
                CrownNumberRow(title:"原浓度 c₁", unit:"mol/L", value:$c1, range:0.1...12, step:0.1)
                CrownNumberRow(title:"原体积 V₁", unit:"mL", value:$v1, range:5...500, step:5)
                CrownNumberRow(title:"终体积 V₂", unit:"mL", value:$v2, range:10...1000, step:10)
            }
            Button("计算") { result = solved("chemistry", query) }
            if !result.isEmpty { Text(PaperMath.display(result, chemistry:true)).foregroundStyle(.mint) }
            #if AWAI_ENGINE
            NavigationLink("转入离线问答") { ChatView(draft:doc) }
            #endif
        }.navigationTitle("化学结构录入")
        .onChange(of:kind) { _,_ in result="" }
    }
}

struct BioDataForm: View {
    @State private var kind = 0
    @State private var first = "Aa"
    @State private var second = "Aa"
    @State private var diFirst = "AaBb"
    @State private var diSecond = "AaBb"
    @State private var traits: Set<String> = ["父正母正女患"]
    @State private var marked = 50.0
    @State private var caught = 40.0
    @State private var recaptured = 10.0
    @State private var samples = "12,14,15,15,14"
    @State private var result = ""
    private let cues = ["父正母正女患","父正母正子患","父患母患女正","父患母患子正","母患子正","父患女正"]

    private var query: String {
        switch kind {
        case 0: return first + "*" + second
        case 1: return diFirst + "*" + diSecond
        case 2: return "系谱:" + cues.filter { traits.contains($0) }.joined(separator:";")
        case 3: return String(format:"标记重捕:M=%.6g,n=%.6g,m=%.6g", marked, caught, recaptured)
        default: return "统计:" + samples
        }
    }
    private var doc: QuestionDocument {
        QuestionDocument(mode:"biology", question:query, diagram:"biology", values:["input":query])
    }

    var body: some View {
        Form {
            Picker("类型", selection:$kind) {
                Text("单基因杂交").tag(0)
                Text("两对基因").tag(1)
                Text("系谱推断").tag(2)
                Text("标记重捕").tag(3)
                Text("实验统计").tag(4)
            }
            if kind == 0 {
                Picker("亲本 1", selection:$first) { ForEach(["AA","Aa","aa"],id:\.self) { Text($0) } }
                Picker("亲本 2", selection:$second) { ForEach(["AA","Aa","aa"],id:\.self) { Text($0) } }
            } else if kind == 1 {
                Picker("亲本 1", selection:$diFirst) { ForEach(["AaBb","AABb","Aabb","aaBb","aabb"],id:\.self) { Text($0) } }
                Picker("亲本 2", selection:$diSecond) { ForEach(["AaBb","Aabb","aaBb","aabb"],id:\.self) { Text($0) } }
            } else if kind == 2 {
                ForEach(cues, id:\.self) { cue in
                    Toggle(cue, isOn:Binding(
                        get: { traits.contains(cue) },
                        set: { on in if on { traits.insert(cue) } else { traits.remove(cue) } }
                    ))
                }
            } else if kind == 3 {
                CrownNumberRow(title:"初捕标记 M", unit:"只", value:$marked, range:5...500, step:5)
                CrownNumberRow(title:"重捕总数 n", unit:"只", value:$caught, range:5...500, step:5)
                CrownNumberRow(title:"重捕标记 m", unit:"只", value:$recaptured, range:1...200, step:1)
            } else {
                TextField("逗号分隔数值", text:$samples)
            }
            Button("计算") { result = solved("biology", query) }
            if !result.isEmpty { Text(PaperMath.display(result)).foregroundStyle(.mint) }
            #if AWAI_ENGINE
            NavigationLink("转入离线问答") { ChatView(draft:doc) }
            #endif
        }.navigationTitle("生物与实验")
        .onChange(of:kind) { _,_ in result="" }
    }
}
