import SwiftUI

private struct FigureKind: Identifiable {
    let id: String
    let items: [String]
    let relations: [String]
    let annotations: [String]

    static func options(_ mode:String) -> [FigureKind] {
        let samples: [FigureKind]
        switch mode {
        case "physics":
            samples = [
                .init(id:"电路",items:["节点","电源","定值电阻","滑动变阻器","开关","电流表","电压表","灯泡"],
                      relations:["导线","连接正极","连接负极","串联","并联"],annotations:["V","Ω","A","闭合","断开"]),
                .init(id:"力学",items:["物块","滑轮","水平面","斜面","弹簧","轻绳","小球","受力箭头"],
                      relations:["置于","以绳连接","接触","悬挂于","沿面向上","沿面向下"],annotations:["kg","m","m/s","m/s²","°","N","μ"]),
                .init(id:"电磁场",items:["正电荷","负电荷","场区","电场线","磁场","边界","速度箭头","圆心"],
                      relations:["射入","射出","垂直","平行","相切"],annotations:["C","T","V/m","m/s","垂直纸面向里","垂直纸面向外"])
            ]
        case "chemistry":
            samples = [
                .init(id:"实验装置",items:["试管","烧瓶","导管","漏斗","洗气瓶","集气瓶","量筒","电极","溶液","气体"],
                      relations:["连接","长管进入","短管接出","通向液面下","通向液面上","装有"],annotations:["mL","L","g","mol/L","℃","标签"])
            ]
        case "biology":
            samples = [
                .init(id:"遗传系谱",items:["男","女","患病男","患病女","性别未知"],
                      relations:["配偶","父母之一","同胞"],annotations:["代数","编号","表型","已知基因型"]),
                .init(id:"生物实验",items:["实验组","对照组","样本","处理","测量指标"],
                      relations:["接受处理","观察","相同条件","作为对照"],annotations:["时间","温度","浓度","数值","单位"])
            ]
        default:
            samples = [
                .init(id:"几何",items:["点","直线","线段","平面","圆","圆心","角","三角形"],
                      relations:["经过","在其上","相交","平行","垂直","相切","中点","等长"],annotations:["坐标","长度","半径","°","标号"]),
                .init(id:"函数图",items:["横轴","纵轴","曲线","直线","点","空心点","实心点","渐近线"],
                      relations:["经过","相交","相切","平行","垂直"],annotations:["坐标","标号","区间","刻度"])
            ]
        }
        return samples + [
            .init(id:"数据表与曲线",items:["横轴","纵轴","列","行","曲线","数据点"],
                  relations:["属于","相交","经过","对应"],annotations:["数值","刻度","单位","坐标","表头"])
        ]
    }
}

private struct FigureNode: Identifiable, Codable {
    let id: Int
    var type: String
    var label: String
    var description: String { "\(id)·\(type) \(label)" }
}

private struct FigureLink: Identifiable, Codable {
    let id: UUID
    let a,b: Int
    let relation: String
    var description: String { "\(a) — \(relation) → \(b)" }
}

private struct Draft: Codable {
    var text = ""
    var nodes: [FigureNode] = []
    var links: [FigureLink] = []
}

struct FigureList: View {
    let mode: String
    var body: some View {
        List(FigureKind.options(mode)) { kind in
            NavigationLink(kind.id) { FigureEditor(mode:mode, kind:kind) }
        }.navigationTitle("录入题图")
    }
}

private struct FigureEditor: View {
    let mode: String
    let kind: FigureKind
    @State private var draft = Draft()
    @State private var node = 0
    @State private var annotation = ""
    @State private var source = 0
    @State private var dest = 1
    @State private var relation = 0
    @State private var undo: [Draft] = []
    @State private var loaded = false

    var key: String { "figure.\(mode).\(kind.id)" }
    var summary: String {
        let objects = draft.nodes.map(\.description).joined(separator:"；")
        let edges = draft.links.map(\.description).joined(separator:"；")
        return "\(kind.id)图。对象为 \(objects)。" + (edges.isEmpty ? "" : "关系为 \(edges)。") + draft.text
    }
    var doc: QuestionDocument {
        QuestionDocument(mode:mode, question:summary, diagram:kind.id,
            values:Dictionary(uniqueKeysWithValues:draft.nodes.map { (String($0.id),$0.description) }))
    }

    func remember() {
        if undo.count >= 20 { undo.removeFirst() }
        undo.append(draft)
    }
    func save() {
        guard loaded, let bytes = try? JSONEncoder().encode(draft) else { return }
        UserDefaults.standard.set(bytes, forKey:key)
    }

    var body: some View {
        List {
            Section("按图面标注录入") {
                TextField("题干与所求",text:$draft.text)
                NavigationLink("符号键盘") { SymbolPad(text:$draft.text) }
                Picker("对象",selection:$node) {
                    ForEach(kind.items.indices,id:\.self) { i in Text(kind.items[i]).tag(i) }
                }
                TextField("名称和数值",text:$annotation)
                ScrollView(.horizontal) {
                    HStack {
                        ForEach(kind.annotations,id:\.self) { a in
                            Button(a) { annotation += a }.buttonStyle(.bordered)
                        }
                    }
                }
                Button("添加 \(kind.items[node])") {
                    remember()
                    draft.nodes.append(FigureNode(id:draft.nodes.count+1,type:kind.items[node],label:annotation))
                    annotation=""
                    dest=draft.nodes.count-1
                    if source==dest { source=0 }
                    save()
                }.disabled(draft.nodes.count >= 16)
            }
            if !draft.nodes.isEmpty {
                Section("简图 · 仅表示连接") {
                    FigurePreview(draft:draft)
                    ForEach($draft.nodes) { $n in
                        VStack(alignment:.leading) {
                            Text("\(n.id)·\(n.type)").font(.footnote)
                            TextField("修改标注",text:$n.label)
                        }
                    }
                }
            }
            if draft.nodes.count >= 2 {
                Section("连接或标注关系") {
                    Picker("从",selection:$source) {
                        ForEach(draft.nodes.indices,id:\.self) { i in Text(draft.nodes[i].description).tag(i) }
                    }
                    Picker("关系",selection:$relation) {
                        ForEach(kind.relations.indices,id:\.self) { i in Text(kind.relations[i]).tag(i) }
                    }
                    Picker("到",selection:$dest) {
                        ForEach(draft.nodes.indices,id:\.self) { i in Text(draft.nodes[i].description).tag(i) }
                    }
                    Button("添加关系") {
                        guard draft.nodes.indices.contains(source), draft.nodes.indices.contains(dest) else { return }
                        remember()
                        draft.links.append(FigureLink(id:UUID(),a:source+1,b:dest+1,relation:kind.relations[relation]))
                        save()
                    }.disabled(source==dest || draft.links.count >= 32)
                    ForEach(draft.links) { edge in Text(edge.description).font(.caption2) }
                }
            }
            Section {
                Button("撤销上次添加") {
                    if let old=undo.popLast() {
                        draft=old; source=0; dest=1; save()
                    }
                }.disabled(undo.isEmpty)
                if !draft.nodes.isEmpty {
                    Text(PaperMath.display(summary, chemistry:mode == "chemistry")).font(.footnote)
                    #if AWAI_ENGINE
                    NavigationLink("确认并提问") { ChatView(draft:doc) }
                    #endif
                }
                Button("清空本图",role:.destructive) {
                    remember(); draft=Draft(); source=0; dest=1; save()
                }
            }
        }.navigationTitle(kind.id)
         .onAppear {
            if !loaded, let data=UserDefaults.standard.data(forKey:key),
               let old=try? JSONDecoder().decode(Draft.self,from:data) { draft=old }
            loaded=true
         }
         .onDisappear { save() }
         .onChange(of:draft.text) { _,_ in save() }
         .onChange(of:draft.nodes.map(\.label)) { _,_ in save() }
    }
}

private struct FigurePreview: View {
    let draft: Draft
    var body: some View {
        Canvas { gc,size in
            let width=size.width
            let columns=draft.nodes.count > 6 ? 4 : 3
            func p(_ id:Int) -> CGPoint {
                let k=id-1
                return CGPoint(x:(CGFloat(k % columns)+0.5)*width/CGFloat(columns),
                               y:CGFloat(k/columns)*36+18)
            }
            for edge in draft.links {
                var wire=Path(); wire.move(to:p(edge.a)); wire.addLine(to:p(edge.b))
                gc.stroke(wire,with:.color(.mint),lineWidth:1.8)
            }
            for n in draft.nodes {
                let pt=p(n.id)
                let rect=CGRect(x:pt.x-12,y:pt.y-12,width:24,height:24)
                gc.fill(Path(ellipseIn:rect),with:.color(.indigo))
                gc.draw(Text("\(n.id)").font(.caption2).foregroundStyle(.white),at:pt)
            }
        }.frame(height:CGFloat((draft.nodes.count+(draft.nodes.count > 6 ? 3:2))/(draft.nodes.count > 6 ? 4:3))*36)
    }
}
