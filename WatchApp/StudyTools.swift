import SwiftUI
import Foundation

struct QuestionDocument: Codable {
    var mode: String
    var question: String
    var diagram: String
    var values: [String:String]
}

struct StudyTools: View {
    private let subjects = ["数学","物理","化学","生物","通用"]
    private let modes = ["math","physics","chemistry","biology","general"]
    private let samples = ["x^2-5x+6=0","m=2,a=3,F=?","Fe+O2=Fe2O3","Aa*Aa","(9+3)/4"]
    @AppStorage("toolSubject") private var index = 0
    @State private var prompt = ""
    @State private var answer = ""
    var body: some View {
        List {
            Picker("模式", selection:$index) {
                ForEach(0..<5,id:\.self) { n in Text(subjects[n]).tag(n) }
            }.onChange(of:index) { _, _ in prompt=""; answer="" }
            if index < 4 {
                NavigationLink("录入题图") { FigureList(mode:modes[index]) }
            }
            if index == 1 {
                NavigationLink("直流电路") { CircuitForm() }
                NavigationLink("水平受力") { ForceForm() }
            } else if index == 0 {
                NavigationLink("二次方程") { QuadraticForm() }
            } else if index == 3 {
                NavigationLink("单基因杂交") { CrossForm() }
            }
            Section("题目") {
                TextField("输入条件",text:$prompt)
                Button("例  " + PaperMath.display(samples[index], chemistry:index == 2)) { prompt=samples[index]; answer="" }.font(.caption2)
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
        let result = search ? Lab.decode(awai_search(modes[index],prompt)) : Lab.decode(awai_solve(modes[index],prompt))
        if let value = result["answer"] as? String, !value.isEmpty { answer=value }
        else { answer = search ? "当前词库未命中" : "请检查参数格式，或用离线问答。" }
    }
}

struct SymbolPad: View {
    @Binding var text: String
    let keys = ["7","8","9","÷","4","5","6","×","1","2","3","−","0",".","=","+","x","²","(",")","^",",","?","→"]
    var body: some View {
        ScrollView {
            Text(text.isEmpty ? "输入算式" : PaperMath.display(text)).font(.body.monospacedDigit())
            LazyVGrid(columns:Array(repeating:GridItem(.flexible(),spacing:3),count:4),spacing:3) {
                ForEach(keys,id:\.self) { key in
                    Button(key) { text.append(contentsOf:key) }.buttonStyle(.bordered)
                }
            }
            Button("退格") { if !text.isEmpty { text.removeLast() } }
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
    @State private var voltage = "12"
    @State private var r1 = "6"
    @State private var r2 = "3"
    @State private var result = ""
    var body: some View {
        Form {
            Toggle("并联",isOn:$parallel)
            CircuitDiagram(parallel:parallel)
            TextField("电压 V",text:$voltage)
            TextField("R₁ Ω",text:$r1)
            TextField("R₂ Ω",text:$r2)
            Button("求总电流") {
                guard let u=Double(voltage), let a=Double(r1), let b=Double(r2),
                      u.isFinite, a.isFinite, b.isFinite, a>0, b>0 else {
                    result="电阻须为正数"; return
                }
                let resistance = parallel ? 1/(1/a+1/b) : a+b
                guard resistance.isFinite, resistance > 0 else { result="参数超出范围"; return }
                let doc = QuestionDocument(mode:"physics",question:"U=\(u),R=\(resistance),I=?",
                    diagram:parallel ? "parallel":"series", values:["U":voltage,"R1":r1,"R2":r2])
                result = (parallel ? "1/R=1/R₁+1/R₂" : "R=R₁+R₂") +
                    String(format:"\nR=%.6g Ω\n",resistance) + solved(doc.mode,doc.question)
            }
            Text(PaperMath.display(result)).foregroundStyle(.mint)
        }.navigationTitle(parallel ? "并联":"串联")
        .onChange(of:[voltage,r1,r2,String(parallel)]) { _,_ in result="" }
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
    @State private var mass="2"
    @State private var acceleration="3"
    @State private var result=""
    var body: some View {
        Form {
            Text("＋方向 →\n▔▔ ▣ → a\n────────").foregroundStyle(.mint)
            TextField("质量 kg", text:$mass)
            TextField("加速度 m/s²",text:$acceleration)
            Button("求合力") { result=solved("physics","m=\(mass),a=\(acceleration),F=?") }
            Text(PaperMath.display(result))
        }.navigationTitle("水平受力").onChange(of:[mass,acceleration]) { _,_ in result="" }
    }
}

struct QuadraticForm: View {
    @State private var a="1"
    @State private var b="-5"
    @State private var c="6"
    @State private var result=""
    var body: some View {
        Form {
            Text("ax平方 + bx + c = 0")
            TextField("a",text:$a)
            TextField("b",text:$b)
            TextField("c",text:$c)
            Button("求实根") {
                guard [a,b,c].allSatisfy({ Double($0)?.isFinite == true }) else {
                    result="请输入数值"; return
                }
                let eq="\(a)*x^2" + (b.hasPrefix("-") ? "" : "+") + b + "*x" +
                    (c.hasPrefix("-") ? "" : "+") + c + "=0"
                result=solved("math",eq)
            }
            Text(PaperMath.display(result))
        }.navigationTitle("二次方程").onChange(of:[a,b,c]) { _,_ in result="" }
    }
}

struct CrossForm: View {
    @State private var first="Aa"
    @State private var second="Aa"
    var body: some View {
        Form {
            Picker("亲本 1",selection:$first) { ForEach(["AA","Aa","aa"],id:\.self) { Text($0) } }
            Picker("亲本 2",selection:$second) { ForEach(["AA","Aa","aa"],id:\.self) { Text($0) } }
            Text(PaperMath.display(solved("biology",first+"*"+second))).foregroundStyle(.mint)
        }.navigationTitle("遗传")
    }
}
