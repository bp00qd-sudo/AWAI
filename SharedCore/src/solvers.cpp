#include "solvers.h"

#include <algorithm>
#include <cmath>
#include <iomanip>
#include <locale>
#include <map>
#include <sstream>
#include <stdexcept>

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
    require(p > start && p - start <= 16);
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
        if (take('(')) {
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

Solution physics(string s) {
    for (const auto &tag : {"牛顿第二定律","F=ma","U=IR","欧姆定律","匀变速","动能"}) strip(s,tag);
    if (!s.empty() && (s[0]==',' || s[0]==':')) s.erase(0,1);
    std::map<string,double> values;
    string requested;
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
            bool neg=s[p]=='-';
            if (neg) ++p;
            values[key]=(neg?-1:1)*readNumber(s,p);
        }
        if (p < s.size()) {
            require(s[p++]==',' && p<s.size());
        }
    }
    auto get = [&](const string &key) { require(values.count(key)); return values.at(key); };
    auto accepts = [&](const string &key) { return requested.empty() || requested == key; };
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
        replaceAll(s," ",""); replaceAll(s,"\t","");
        if (mode=="math" || mode=="general") {
            strip(s,"解方程"); strip(s,"计算");
            strip(s,":");
            return Parser(s).parse();
        }
        if (mode=="physics") return physics(s);
        if (mode=="chemistry") {
            strip(s,"配平"); strip(s,":");
            replaceAll(s,"→","="); replaceAll(s,"->","=");
            return balance(s);
        }
        if (mode=="biology") return genetics(s);
    } catch (const Invalid &) {}
    return {};
}
