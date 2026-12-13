#include "solvers.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <iomanip>
#include <locale>
#include <map>
#include <sstream>
#include <stdexcept>
#include <utility>

namespace {
using std::string;

struct Invalid {};
void require(bool condition) { if (!condition) throw Invalid{}; }

void replaceAll(string &s, const string &from, const string &to) {
    size_t n = 0;
    while ((n = s.find(from,n)) != string::npos) {
        s.replace(n,from.size(),to);
        n += to.size();
    }
}

void strip(string &s, const string &prefix) {
    if (s.compare(0,prefix.size(),prefix) == 0) s.erase(0,prefix.size());
}

string fmt(double x) {
    require(std::isfinite(x));
    std::ostringstream stream;
    stream.imbue(std::locale::classic());
    stream << std::setprecision(12) << (x == 0 ? 0 : x);
    return stream.str();
}

bool digit(char c) { return c >= '0' && c <= '9'; }
double readNumber(const string &s, size_t &p) {
    size_t start = p;
    while (digit(s[p])) ++p;
    if (s[p] == '.') {
        ++p;
        while (digit(s[p])) ++p;
    }
    require(p > start);
    if (s[p]=='e' || s[p]=='E') {
        ++p;
        if (s[p]=='-' || s[p]=='+') ++p;
        require(digit(s[p]));
        while (digit(s[p])) ++p;
    }
    require(p - start <= 32);
    std::istringstream in(s.substr(start,p-start));
    in.imbue(std::locale::classic());
    double value;
    require(bool(in >> value) && std::isfinite(value));
    return value;
}

struct Poly {
    double c = 0, b = 0, a = 0;
    bool constant() const { return !a && !b; }
    Poly add(const Poly &r, double sign) const {
        return {c+sign*r.c,b+sign*r.b,a+sign*r.a};
    }
    Poly mul(const Poly &r) const {
        require(!(a && (r.a || r.b)) && !(b && r.a));
        return {c*r.c,b*r.c+c*r.b,a*r.c+b*r.b+c*r.a};
    }
};

class Parser {
    const string &s;
    size_t p = 0;
    bool take(char c) {
        if (s[p] != c) return false;
        ++p;
        return true;
    }
    Poly factor(int depth) {
        require(depth <= 20);
        double sign = take('-') ? -1 : 1;
        if (sign > 0) take('+');
        Poly v;
        if (s.compare(p,3,"sin")==0 || s.compare(p,3,"cos")==0 ||
            s.compare(p,3,"tan")==0) {
            const char fn=s[p];
            p+=3;
            require(take('('));
            Poly arg=sum(depth+1);
            require(arg.constant() && std::isfinite(arg.c) && std::abs(arg.c)<=1e9);
            if (s.compare(p,3,"deg")==0) {
                p+=3;
                arg.c=std::remainder(arg.c,360)*std::acos(-1.0)/180;
            }
            require(take(')'));
            if (fn=='t') require(std::abs(std::cos(arg.c))>1e-13);
            v.c=fn=='s'?std::sin(arg.c):fn=='c'?std::cos(arg.c):std::tan(arg.c);
            if (std::abs(v.c)<1e-14) v.c=0;
        } else if (s.compare(p,2,"pi")==0) {
            p+=2;
            v.c=std::acos(-1.0);
        } else if (take('(')) {
            v = sum(depth+1);
            require(take(')'));
        } else if (take('x')) v.b = 1;
        else v.c = readNumber(s,p);
        if (take('^')) {
            const bool negative = take('-');
            double exponent = readNumber(s,p);
            if (negative) exponent = -exponent;
            if (v.constant()) {
                require(!(v.c == 0 && exponent <= 0));
                v.c = std::pow(v.c,exponent);
                require(std::isfinite(v.c));
            } else {
                require(exponent == 2 || exponent == 1);
                if (exponent == 2) v = v.mul(v);
            }
        }
        return v.mul({sign});
    }
    Poly product(int depth) {
        Poly v = factor(depth);
        for (;;) {
            if (take('*') || s[p] == 'x' || s[p] == '(') v = v.mul(factor(depth));
            else if (take('/')) {
                auto q = factor(depth);
                require(q.constant() && q.c != 0);
                v = v.mul({1/q.c});
            } else return v;
        }
    }
    Poly sum(int depth) {
        Poly v = product(depth);
        while (s[p] == '+' || s[p] == '-') {
            char op = s[p++];
            v = v.add(product(depth), op=='+' ? 1 : -1);
        }
        return v;
    }
public:
    explicit Parser(const string &input): s(input) {}
    Solution parse() {
        auto v = sum(0);
        bool equation = take('=');
        if (equation) v = v.add(sum(0),-1);
        require(p == s.size() && std::isfinite(v.a) && std::isfinite(v.b) && std::isfinite(v.c));
        if (!equation) {
            require(v.constant() && s.find('x') == string::npos);
            return {"arithmetic","计算结果为 " + fmt(v.c)};
        }
        require(s.find('x') != string::npos);
        if (!v.a) {
            if (!v.b) return {"linear", v.c == 0 ? "任意实数 x 都满足方程。" : "方程无解。"};
            return {"linear","移项后，x=" + fmt(-v.c/v.b)};
        }
        double d = v.b*v.b-4*v.a*v.c;
        string delta = "判别式 Δ=" + fmt(d) + "。";
        if (d < 0) return {"quadratic",delta + "没有实数根。"};
        if (!d) return {"quadratic",delta + "重根 x=" + fmt(-v.b/(2*v.a))};
        double q = -0.5*(v.b+std::copysign(std::sqrt(d),v.b));
        double x1=q/v.a, x2=v.c/q;
        if (x1>x2) std::swap(x1,x2);
        return {"quadratic",delta + "实根 x=" + fmt(x1) + " 或 " + fmt(x2)};
    }
};

using Values=std::map<string,double>;

double signedNumber(const string &s, size_t &p) {
    bool negative=s[p]=='-';
    if (negative || s[p]=='+') ++p;
    return (negative ? -1 : 1)*readNumber(s,p);
}

// Expanded terms only. In linear mode index 2 denotes y, otherwise x².
using Terms = std::array<double, 13>;
Terms expanded(const string &s, bool linear) {
    Terms terms{};
    require(!s.empty());
    size_t p=0;
    while (p<s.size()) {
        int sign=s[p]=='-' ? -1 : 1;
        if (s[p]=='+' || s[p]=='-') ++p;
        else require(p==0);
        bool number=digit(s[p]) || s[p]=='.';
        double k=number ? readNumber(s,p) : 1;
        bool product=s[p]=='*';
        if (product) {
            require(number);
            ++p;
        }
        size_t degree=0;
        if (s[p]=='x' || (linear && s[p]=='y')) {
            degree=s[p++]=='x' ? 1 : 2;
            if (!linear && s[p]=='^') {
                ++p;
                require(digit(s[p]));
                degree=0;
                while (digit(s[p])) {
                    degree=degree*10+s[p++]-'0';
                    require(degree<terms.size());
                }
            }
        } else require(number && !product);
        terms[degree]+=sign*k;
        require(std::isfinite(terms[degree]));
    }
    return terms;
}

Solution derivative(string s) {
    strip(s,"求导"); strip(s,":"); strip(s,"f(x)=");
    const Terms a=expanded(s,false);
    string result;
    for (int i=12;i>=1;--i) {
        double v=i*a[i];
        if (!v) continue;
        if (v<0) result+="-";
        else if (!result.empty()) result+="+";
        if (i==1 || std::abs(v)!=1) result+=fmt(std::abs(v));
        if (i>=2) result+="x";
        if (i>2) result+="^"+std::to_string(i-1);
    }
    return {"derivative",string("逐项使用幂函数求导法则，f'(x)=")+(result.empty()?"0":result)};
}

Solution linearSystem(string s) {
    strip(s,"方程组"); strip(s,"组"); strip(s,":");
    const size_t separator=s.find(';');
    require(separator!=string::npos);
    auto row=[](const string &equation) {
        auto eq=equation.find('=');
        require(eq!=string::npos);
        Terms left=expanded(equation.substr(0,eq),true);
        Terms right=expanded(equation.substr(eq+1),true);
        for (int j=0;j<3;++j) {
            left[j]-=right[j];
            require(std::abs(left[j])<=1e6 && std::floor(left[j])==left[j]);
        }
        return left;
    };
    const auto a=row(s.substr(0,separator)), b=row(s.substr(separator+1));
    // Integral coefficients capped at 1e6 give exact 2x2 determinants.
    double d=a[1]*b[2]-b[1]*a[2];
    double dx=a[2]*b[0]-b[2]*a[0], dy=a[0]*b[1]-b[0]*a[1];
    if (!d) {
        bool contradiction=dx || dy || (!a[1] && !a[2] && a[0]) || (!b[1] && !b[2] && b[0]);
        return {"linear_system",contradiction ? "方程组无解。" : "方程组有无穷多组解。"};
    }
    return {"linear_system","系数行列式 Δ="+fmt(d)+"，x="+fmt(dx/d)+"，y="+fmt(dy/d)};
}

Solution dotProduct(string s) {
    strip(s,"向量"); strip(s,"点积"); strip(s,"数量积"); strip(s,":");
    replaceAll(s,"·",";");
    size_t p=0;
    auto vector=[&] {
        require(s[p]=='(');
        ++p;
        std::array<double,3> v{};
        size_t n=0;
        for (;;) {
            require(n<3);
            v[n++]=signedNumber(s,p);
            if (s[p]!=',') break;
            ++p;
        }
        require(n>=2 && s[p]==')');
        ++p;
        return std::make_pair(v,n);
    };
    auto a=vector();
    require(s[p]==';' || s[p]==',');
    ++p;
    auto b=vector();
    require(p==s.size() && a.second==b.second);
    double sum=0;
    for (size_t i=0;i<a.second;++i) sum+=a.first[i]*b.first[i];
    return {"dot_product","对应坐标相乘后相加，a·b="+fmt(sum)};
}

Values parameters(const string &s, string &requested) {
    Values values;
    size_t p = 0;
    while (p<s.size()) {
        size_t end=s.find('=',p);
        if (end==string::npos) {
            string last = s.substr(p);
            strip(last,"求");
            require(!last.empty() && requested.empty());
            requested=last;
            break;
        }
        string key=s.substr(p,end-p);
        require(!key.empty() && !values.count(key));
        p=end+1;
        if (s[p]=='?') {
            require(requested.empty());
            requested=key;
            ++p;
        } else {
            values[key]=signedNumber(s,p);
        }
        if (p < s.size()) {
            require(s[p++]==',' && p<s.size());
        }
    }
    return values;
}

Solution sequence(string s) {
    const bool ap = s.find("等差")==0;
    strip(s,ap ? "等差":"等比");
    strip(s,"数列"); strip(s,":");
    string requested;
    auto m=parameters(s,requested);
    const char *key = ap ? "d" : "q";
    require(requested.empty() && m.size()==3 && m.count("n") && m.count("a1") && m.count(key));
    const double n=m.at("n"), a=m.at("a1"), r=m.at(key);
    require(n>=1 && n<=1000000 && std::floor(n)==n);
    double last, sum;
    if (ap) {
        last=a+(n-1)*r;
        sum=n*(a+last)/2;
    } else {
        require(a!=0 && r!=0);
        last=a*std::pow(r,n-1);
        if (r==1) sum=a*n;
        else if (r>0 && std::abs(r-1)<0.01)
            sum=a*std::expm1(n*std::log(r))/(r-1);
        else sum=(last*r-a)/(r-1);
        require(last!=0);
    }
    return {ap?"arithmetic_sequence":"geometric_sequence",
        "第 "+fmt(n)+" 项为 "+fmt(last)+"，前 "+fmt(n)+" 项和为 "+fmt(sum)+"。"};
}

Solution physics(string s) {
    const bool horizontal=s.find("平抛")==0;
    const bool incline=s.find("斜面")==0;
    const bool gravity=s.find("重力")==0;
    const bool parallel=s.find("并联")==0;
    const bool circuit=parallel || s.find("串联")==0;
    for (const auto &tag : {"牛顿第二定律","F=ma","U=IR","欧姆定律","匀变速","动能","串联","并联",
                           "平抛","斜面","重力"}) strip(s,tag);
    replaceAll(s,"θ","theta"); replaceAll(s,"μ","mu"); replaceAll(s,"v₀","v0");
    if (incline) {
        size_t angle=s.find("theta=");
        if (angle!=string::npos) {
            size_t end=s.find(',',angle);
            if (end==string::npos) end=s.size();
            if (s.compare(end-2,2,"°")==0) s.erase(end-2,2);
        }
    }
    if (!s.empty() && (s[0]==',' || s[0]==':')) s.erase(0,1);
    string requested;
    auto values=parameters(s,requested);
    auto get = [&](const string &key) { require(values.count(key)); return values.at(key); };
    auto accepts = [&](const string &key) { return requested.empty() || requested == key; };
    if (horizontal) {
        require(values.size()==3 && (accepts("x") || accepts("t")));
        const double g=get("g"), h=get("h"), v=get("v0");
        require(g>0 && h>=0 && v>=0);
        double t=std::sqrt(2*h/g);
        return {"horizontal","忽略空气阻力，t=√(2h/g)="+fmt(t)+" s，水平位移 x=v₀t="+fmt(v*t)+" m"};
    }
    if (incline) {
        require(values.size()==(values.count("mu") ? 3u : 2u) && accepts("a"));
        const double theta=get("theta"), g=get("g"), mu=values.count("mu") ? get("mu") : 0;
        require(theta>0 && theta<90 && g>0 && mu>=0);
        const double angle=theta*std::acos(-1.0)/180;
        double ratio=std::sin(angle)-mu*std::cos(angle);
        if (std::abs(ratio)<1e-15) ratio=0;
        double accel=g*ratio;
        return {"incline",string(mu ? "物体正在下滑，沿斜面向下为正，a=g(sinθ−μcosθ)=" :
                                     "光滑斜面，沿斜面向下的加速度 a=g sinθ=")+fmt(accel)+" m/s²"};
    }
    if (gravity || (values.count("m") && values.count("g"))) {
        require(values.size()==2 && get("m")>0 && get("g")>0 && accepts("G"));
        return {"gravity","重力方向竖直向下，大小 G=mg="+fmt(get("m")*get("g"))+" N"};
    }
    if (circuit) {
        bool voltage=values.count("U");
        require(values.size()==(voltage ? 3u : 2u) &&
                (accepts("R") || (voltage && accepts("I"))));
        const double a=get("R1"), b=get("R2");
        require(a>0 && b>0);
        const double r=parallel ? 1/(1/a+1/b) : a+b;
        require(r>0);
        string answer=parallel ? "并联，1/R=1/R₁+1/R₂" : "串联，R=R₁+R₂";
        answer+="，总电阻 R="+fmt(r)+" Ω";
        if (voltage) answer+="，总电流 I=U/R="+fmt(get("U")/r)+" A";
        return {parallel?"parallel":"series",answer};
    }
    if (values.size()==3 && accepts("v")) {
        require(get("t")>=0);
        return {"velocity","v=v₀+at=" + fmt(get("v0")+get("a")*get("t")) + " m/s"};
    }
    require(values.size()==2);
    if (values.count("m")) require(get("m")>0);
    if (values.count("R")) require(get("R")>0);
    if (values.count("m") && values.count("v") && accepts("Ek"))
        return {"energy","动能 Ek=mv²/2=" + fmt(0.5*get("m")*get("v")*get("v")) + " J"};
    for (const auto &r : {string("Fma"),string("UIR")}) {
        string x=r.substr(0,1), y=r.substr(1,1), z=r.substr(2,1);
        if (values.count(y) && values.count(z) && accepts(x))
            return {"product", x+"="+y+z+"="+fmt(get(y)*get(z))+(x=="F" ? " N" : " V")};
        if (!values.count(x)) continue;
        if (values.count(z) && accepts(y)) {
            require(get(z)!=0 && (x!="F" || get(x)/get(z)>0));
            return {"quotient", y+"="+x+"/"+z+"="+fmt(get(x)/get(z))+(x=="F" ? " kg" : " A")};
        }
        if (values.count(y) && accepts(z)) {
            require(get(y)!=0 && (x!="U" || get(x)/get(y)>0));
            return {"quotient", z+"="+x+"/"+y+"="+fmt(get(x)/get(y))+(x=="F" ? " m/s²" : " Ω")};
        }
    }
    return {};
}

Solution genetics(string s) {
    strip(s,"杂交");
    require(s.size()==5 && (s[2]=='*' || s[2]=='x'));
    char upper=s[0];
    if (upper >= 'a' && upper <= 'z') upper -= 'a'-'A';
    char lower=char(upper+('a'-'A'));
    require(upper>='A' && upper<='Z');
    int counts[3]={0,0,0};
    for (int i=0;i<2;++i) for (int j=3;j<5;++j) {
        require((s[i]==upper || s[i]==lower) && (s[j]==upper || s[j]==lower));
        ++counts[(s[i]==lower)+(s[j]==lower)];
    }
    return {"monohybrid",string("按单基因常染色体分离，子代基因型概率为 ")+upper+upper+" "+
        std::to_string(counts[0]*25)+"%，"+upper+lower+" "+std::to_string(counts[1]*25)+
        "%，"+lower+lower+" "+std::to_string(counts[2]*25)+"%。"};
}
}

Solution solve(const string &mode, const string &input) {
    try {
        require(input.size()<=512);
        string s=input;
        replaceAll(s,"，",","); replaceAll(s,"：",":"); replaceAll(s,"＝","=");
        replaceAll(s,"（","("); replaceAll(s,"）",")");
        replaceAll(s,"−","-"); replaceAll(s,"×","*"); replaceAll(s,"÷","/");
        replaceAll(s,"²","^2"); replaceAll(s,"＋","+"); replaceAll(s,"？","?");
        replaceAll(s,"³","^3"); replaceAll(s,"；",";");
        replaceAll(s," ",""); replaceAll(s,"\t","");
        if (mode=="math" || mode=="general") {
            strip(s,"解方程"); strip(s,"计算");
            strip(s,":");
            if (s.find("求导")==0) return derivative(s);
            if (s.find("点积")==0 || s.find("数量积")==0 || s.find("向量")==0 ||
                s.find("·")!=string::npos) return dotProduct(s);
            if (s.find(';')!=string::npos) return linearSystem(s);
            if (s.find("等差")==0 || s.find("等比")==0) return sequence(s);
            replaceAll(s,"π","pi"); replaceAll(s,"°","deg"); replaceAll(s,"度","deg");
            return Parser(s).parse();
        }
        if (mode=="physics") return physics(s);
        if (mode=="chemistry") {
            if (s.find("物质的量")==0 || s.find("m=")==0 || s.find("M=")==0 || s.find("n=")==0) {
                strip(s,"物质的量"); strip(s,":");
                string requested;
                auto params=parameters(s,requested);
                require((requested.empty() || requested=="n") && params.size()==2 &&
                        params.count("m") && params.count("M") && params.at("m")>=0 && params.at("M")>0);
                return {"moles","质量用 g，摩尔质量用 g/mol，n=m/M="+fmt(params.at("m")/params.at("M"))+" mol"};
            }
            if (s.find("摩尔质量")==0) {
                strip(s,"摩尔质量"); strip(s,":");
                return molarMass(s);
            }
            strip(s,"配平"); strip(s,":");
            replaceAll(s,"→","="); replaceAll(s,"->","=");
            return balance(s);
        }
        if (mode=="biology") return genetics(s);
    } catch (const Invalid &) {}
    return {};
}
