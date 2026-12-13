#include "solvers.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <iomanip>
#include <limits>
#include <locale>
#include <map>
#include <numeric>
#include <sstream>
#include <stdexcept>
#include <utility>
#include <vector>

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
        } else if (s.compare(p,4,"sqrt")==0 || s.compare(p,5,"log10")==0 ||
                   s.compare(p,3,"abs")==0 || s.compare(p,2,"ln")==0 || s.compare(p,2,"lg")==0) {
            const char fn=s[p];
            const bool isLog10 = s.compare(p,5,"log10")==0 || s.compare(p,2,"lg")==0;
            p += s.compare(p,5,"log10")==0 ? 5 : s.compare(p,4,"sqrt")==0 ? 4 :
                 s.compare(p,3,"abs")==0 ? 3 : 2;
            require(take('('));
            Poly arg=sum(depth+1);
            require(take(')') && arg.constant() && std::isfinite(arg.c));
            if (fn=='s') { require(arg.c>=0); v.c=std::sqrt(arg.c); }
            else if (fn=='a') v.c=std::abs(arg.c);
            else { require(arg.c>0); v.c=isLog10 ? std::log10(arg.c) : std::log(arg.c); }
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

// Expanded terms only. In linear mode indices 1,2,3 denote x,y,z; otherwise x^k.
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
        if (s[p]=='x' || (linear && (s[p]=='y' || s[p]=='z'))) {
            char var=s[p++];
            degree=var=='x' ? 1 : (var=='y' ? 2 : 3);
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
    const size_t first=s.find(';');
    require(first!=string::npos);
    const size_t second=s.find(';',first+1);
    auto row=[](const string &equation, bool three) {
        auto eq=equation.find('=');
        require(eq!=string::npos);
        Terms left=expanded(equation.substr(0,eq),true);
        Terms right=expanded(equation.substr(eq+1),true);
        const int vars = three ? 4 : 3;
        const double cap = three ? 1e4 : 1e6;
        if (!three) require(left[3]==0 && right[3]==0);
        for (int j=0;j<vars;++j) {
            left[j]-=right[j];
            require(std::abs(left[j])<=cap && std::floor(left[j])==left[j]);
        }
        return left;
    };
    if (second==string::npos) {
        const auto a=row(s.substr(0,first),false), b=row(s.substr(first+1),false);
        // Integral coefficients capped at 1e6 give exact 2x2 determinants.
        double d=a[1]*b[2]-b[1]*a[2];
        double dx=a[2]*b[0]-b[2]*a[0], dy=a[0]*b[1]-b[0]*a[1];
        if (!d) {
            bool contradiction=dx || dy || (!a[1] && !a[2] && a[0]) || (!b[1] && !b[2] && b[0]);
            return {"linear_system",contradiction ? "方程组无解。" : "方程组有无穷多组解。"};
        }
        return {"linear_system","系数行列式 Δ="+fmt(d)+"，x="+fmt(dx/d)+"，y="+fmt(dy/d)};
    }
    require(s.find(';',second+1)==string::npos);
    const auto r0=row(s.substr(0,first),true);
    const auto r1=row(s.substr(first+1,second-first-1),true);
    const auto r2=row(s.substr(second+1),true);
    auto det3=[](std::int64_t a00,std::int64_t a01,std::int64_t a02,
                 std::int64_t a10,std::int64_t a11,std::int64_t a12,
                 std::int64_t a20,std::int64_t a21,std::int64_t a22) {
        return a00*(a11*a22-a12*a21) - a01*(a10*a22-a12*a20) + a02*(a10*a21-a11*a20);
    };
    std::int64_t m[3][4];
    const Terms rows3[3]={r0,r1,r2};
    for (int i=0;i<3;++i) {
        m[i][0]=static_cast<std::int64_t>(rows3[i][1]);
        m[i][1]=static_cast<std::int64_t>(rows3[i][2]);
        m[i][2]=static_cast<std::int64_t>(rows3[i][3]);
        m[i][3]=-static_cast<std::int64_t>(rows3[i][0]);
    }
    const std::int64_t d =det3(m[0][0],m[0][1],m[0][2],m[1][0],m[1][1],m[1][2],m[2][0],m[2][1],m[2][2]);
    const std::int64_t dx=det3(m[0][3],m[0][1],m[0][2],m[1][3],m[1][1],m[1][2],m[2][3],m[2][1],m[2][2]);
    const std::int64_t dy=det3(m[0][0],m[0][3],m[0][2],m[1][0],m[1][3],m[1][2],m[2][0],m[2][3],m[2][2]);
    const std::int64_t dz=det3(m[0][0],m[0][1],m[0][3],m[1][0],m[1][1],m[1][3],m[2][0],m[2][1],m[2][3]);
    if (!d) {
        bool contradiction = dx || dy || dz;
        return {"linear_system",contradiction ? "三元一次方程组无解。" : "三元一次方程组系数行列式为零，无唯一解。"};
    }
    return {"linear_system","系数行列式 Δ="+fmt(double(d))+"，x="+fmt(double(dx)/d)+
        "，y="+fmt(double(dy)/d)+"，z="+fmt(double(dz)/d)};
}

std::pair<std::array<double,3>,size_t> readPoint(const string &s, size_t &p) {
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
    return {v,n};
}

Solution dotProduct(string s) {
    strip(s,"向量"); strip(s,"点积"); strip(s,"数量积"); strip(s,":");
    replaceAll(s,"·",";");
    size_t p=0;
    auto a=readPoint(s,p);
    require(s[p]==';' || s[p]==',');
    ++p;
    auto b=readPoint(s,p);
    require(p==s.size() && a.second==b.second);
    double sum=0, na2=0, nb2=0;
    for (size_t i=0;i<a.second;++i) {
        sum+=a.first[i]*b.first[i];
        na2+=a.first[i]*a.first[i];
        nb2+=b.first[i]*b.first[i];
    }
    double na=std::sqrt(na2), nb=std::sqrt(nb2);
    string out="对应坐标相乘后相加，a·b="+fmt(sum)+"，|a|="+fmt(na)+"，|b|="+fmt(nb);
    if (na>0 && nb>0) {
        double cosT=std::max(-1.0,std::min(1.0,sum/(na*nb)));
        if (std::abs(cosT)<1e-14) cosT=0;
        out+="，cosθ="+fmt(cosT);
        if (cosT==0) out+="（两向量垂直）";
    }
    return {"dot_product",out};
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

std::int64_t chooseExact(int n, int k) {
    require(k>=0 && k<=n && n<=60);
    if (k>n-k) k=n-k;
    constexpr auto max64 = std::numeric_limits<std::int64_t>::max();
    std::int64_t r=1;
    for (int i=1;i<=k;++i) {
        std::int64_t num=n-k+i, den=i;
        auto g=std::gcd(num,den);
        num/=g; den/=g;
        auto g2=std::gcd(r,den);
        r/=g2; den/=g2;
        require(den==1 && r <= (max64 / num));
        r*=num;
    }
    return r;
}

std::int64_t permuteExact(int n, int k) {
    require(k>=0 && k<=n && n<=20);
    constexpr auto max64 = std::numeric_limits<std::int64_t>::max();
    std::int64_t r=1;
    for (int i=0;i<k;++i) {
        std::int64_t f=n-i;
        require(r <= (max64 / f));
        r*=f;
    }
    return r;
}

Solution combinatorics(string s) {
    if (s.find("条件概率")==0) {
        strip(s,"条件概率"); strip(s,":");
        string req;
        auto m=parameters(s,req);
        require(req.empty() && m.size()==2 && m.count("PAB") && m.count("PB"));
        double pab=m.at("PAB"), pb=m.at("PB");
        require(pb>0 && pb<=1 && pab>=0 && pab<=pb);
        return {"conditional_probability","由条件概率定义，P(A|B)=P(A∩B)/P(B)="+fmt(pab/pb)};
    }
    if (s.find("二项分布")==0) {
        strip(s,"二项分布"); strip(s,":");
        string req;
        auto m=parameters(s,req);
        require(req.empty() && m.count("n") && m.count("p") && (m.size()==2 || (m.size()==3 && m.count("k"))));
        double dn=m.at("n"), p=m.at("p");
        require(dn>=1 && dn<=1000 && std::floor(dn)==dn && p>=0 && p<=1);
        double ex=dn*p, dx=dn*p*(1-p);
        string out="X~B("+fmt(dn)+","+fmt(p)+")，期望 E(X)=np="+fmt(ex)+"，方差 D(X)=np(1-p)="+fmt(dx);
        if (m.count("k")) {
            double dk=m.at("k");
            require(dn<=60 && dk>=0 && dk<=dn && std::floor(dk)==dk);
            int n=int(dn), k=int(dk);
            double prob=double(chooseExact(n,k))*std::pow(p,k)*std::pow(1-p,n-k);
            out+="，P(X="+std::to_string(k)+")="+fmt(prob);
        }
        return {"binomial",out};
    }
    const bool isPerm = s.find("排列")==0 || s.find("A(")==0;
    const bool isComb = s.find("组合")==0 || s.find("C(")==0;
    require(isPerm || isComb);
    int n=-1, k=-1;
    if (s.find("A(")==0 || s.find("C(")==0) {
        size_t p=2;
        double dn=readNumber(s,p);
        require(s[p++]==',');
        double dk=readNumber(s,p);
        require(s[p++]==')' && p==s.size());
        require(std::floor(dn)==dn && std::floor(dk)==dk && dn>=0 && dk>=0 && dn<=60);
        n=int(dn); k=int(dk);
    } else {
        strip(s,isPerm ? "排列" : "组合"); strip(s,":");
        string req;
        auto m=parameters(s,req);
        require(req.empty() && m.size()==2 && m.count("n") && m.count("k"));
        double dn=m.at("n"), dk=m.at("k");
        require(std::floor(dn)==dn && std::floor(dk)==dk && dn>=0 && dk>=0 && dn<=60);
        n=int(dn); k=int(dk);
    }
    if (isPerm) {
        auto v=permuteExact(n,k);
        return {"permutation","排列数 A("+std::to_string(n)+","+std::to_string(k)+")="+std::to_string(v)};
    }
    auto v=chooseExact(n,k);
    return {"combination","组合数 C("+std::to_string(n)+","+std::to_string(k)+")="+std::to_string(v)};
}

Solution geometry(string s) {
    if (s.find("两点")==0) {
        strip(s,"两点"); strip(s,":");
        size_t p=0;
        auto a=readPoint(s,p);
        require(s[p]==';' || s[p]==',');
        ++p;
        auto b=readPoint(s,p);
        require(p==s.size() && a.second==b.second);
        double d2=0;
        string mid="(";
        for (size_t i=0;i<a.second;++i) {
            double diff=b.first[i]-a.first[i];
            d2+=diff*diff;
            if (i) mid+=",";
            mid+=fmt(0.5*(a.first[i]+b.first[i]));
        }
        mid+=")";
        string out="两点距离 d="+fmt(std::sqrt(d2))+"，中点 M="+mid;
        if (a.second==2) {
            double dx=b.first[0]-a.first[0], dy=b.first[1]-a.first[1];
            if (std::abs(dx)<1e-14) out+="，连线垂直于 x 轴（斜率不存在）";
            else out+="，斜率 k="+fmt(dy/dx);
        }
        return {"two_points",out};
    }
    if (s.find("点到直线")==0) {
        strip(s,"点到直线"); strip(s,":");
        string req;
        auto m=parameters(s,req);
        require(req.empty() && m.size()==5 && m.count("x0") && m.count("y0") &&
                m.count("A") && m.count("B") && m.count("C"));
        double A=m.at("A"), B=m.at("B"), C=m.at("C"), x0=m.at("x0"), y0=m.at("y0");
        double denom=std::hypot(A,B);
        require(denom>0);
        double d=std::abs(A*x0+B*y0+C)/denom;
        return {"point_line_distance","点到直线距离 d=|Ax₀+By₀+C|/√(A²+B²)="+fmt(d)};
    }
    if (s.find("椭圆")==0) {
        strip(s,"椭圆"); strip(s,":");
        string req;
        auto m=parameters(s,req);
        require(req.empty() && m.size()==2 && m.count("a") && m.count("b"));
        double a=m.at("a"), b=m.at("b");
        require(a>b && b>0);
        double c=std::sqrt(a*a-b*b);
        return {"ellipse","椭圆半焦距 c=√(a²−b²)="+fmt(c)+"，焦距 2c="+fmt(2*c)+"，离心率 e=c/a="+fmt(c/a)};
    }
    strip(s,"双曲线"); strip(s,":");
    string req;
    auto m=parameters(s,req);
    require(req.empty() && m.size()==2 && m.count("a") && m.count("b"));
    double a=m.at("a"), b=m.at("b");
    require(a>0 && b>0);
    double c=std::hypot(a,b);
    return {"hyperbola","双曲线半焦距 c=√(a²+b²)="+fmt(c)+"，焦距 2c="+fmt(2*c)+
        "，离心率 e=c/a="+fmt(c/a)+"，渐近线斜率 ±b/a=±"+fmt(b/a)};
}

Solution physics(string s) {
    const bool horizontal=s.find("平抛")==0;
    const bool incline=s.find("斜面")==0;
    const bool gravity=s.find("重力")==0;
    const bool parallel=s.find("并联")==0;
    const bool circuit=parallel || s.find("串联")==0;
    const bool dispTag=s.find("位移")==0;
    const bool circular=s.find("圆周")==0;
    const bool collision=s.find("碰撞")==0;
    const bool closed=s.find("闭合电路")==0;
    const bool nodal=s.find("节点电压")==0 || s.find("节点")==0;
    const bool coulomb=s.find("库仑")==0;
    const bool lorentz=s.find("洛伦兹")==0;
    const bool induction=s.find("电磁感应")==0;
    const bool cutting=s.find("切割")==0;
    const bool deflect=s.find("电场偏转")==0;
    for (const auto &tag : {"牛顿第二定律","F=ma","U=IR","欧姆定律","匀变速","动能","串联","并联",
                           "平抛","斜面","重力","位移","圆周","碰撞","闭合电路","节点电压","节点",
                           "库仑","洛伦兹","电磁感应","切割","电场偏转"}) strip(s,tag);
    replaceAll(s,"θ","theta"); replaceAll(s,"μ","mu"); replaceAll(s,"v₀","v0");
    replaceAll(s,"ω","omega"); replaceAll(s,"ΔΦ","dPhi"); replaceAll(s,"Δt","dt");
    if (incline || cutting) {
        size_t angle=s.find("theta=");
        if (angle!=string::npos) {
            size_t end=s.find(',',angle);
            if (end==string::npos) end=s.size();
            if (end>=2 && s.compare(end-2,2,"°")==0) s.erase(end-2,2);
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
    if (circular) {
        const double r=get("r");
        require(r>0);
        double a=0;
        if (values.count("v")) {
            require(!values.count("omega") && values.size()==(values.count("m") ? 3u : 2u));
            double v=get("v");
            a=v*v/r;
        } else {
            require(values.count("omega") && values.size()==(values.count("m") ? 3u : 2u));
            double w=get("omega");
            a=w*w*r;
        }
        string out="向心加速度 a="+fmt(a)+" m/s²";
        if (values.count("m")) {
            double m=get("m");
            require(m>0);
            out+="，向心力 F=ma="+fmt(m*a)+" N";
        }
        return {"circular",out};
    }
    if (collision) {
        require(values.size()==4 && requested.empty());
        double m1=get("m1"), v1=get("v1"), m2=get("m2"), v2=get("v2");
        require(m1>0 && m2>0);
        double vCommon=(m1*v1+m2*v2)/(m1+m2);
        double ek0=0.5*m1*v1*v1+0.5*m2*v2*v2;
        double ek1=0.5*(m1+m2)*vCommon*vCommon;
        double loss=ek0-ek1;
        if (std::abs(loss)<1e-13) loss=0;
        double u1=((m1-m2)*v1+2*m2*v2)/(m1+m2);
        double u2=((m2-m1)*v2+2*m1*v1)/(m1+m2);
        return {"collision","一维动量守恒：完全非弹性共速 v="+fmt(vCommon)+" m/s（损失动能 "+fmt(loss)+
            " J）；完全弹性碰后 v₁'="+fmt(u1)+" m/s，v₂'="+fmt(u2)+" m/s"};
    }
    if (closed) {
        require(values.size()==3 && (accepts("I") || accepts("U") || accepts("P")));
        double E=get("E"), r=get("r"), R=get("R");
        require(E>0 && r>=0 && R>0);
        double I=E/(R+r), U=I*R, P=I*I*R;
        return {"closed_circuit","闭合电路欧姆定律：总电流 I=E/(R+r)="+fmt(I)+" A，路端电压 U="+
            fmt(U)+" V，输出功率 P="+fmt(P)+" W"};
    }
    if (nodal) {
        if (values.count("E1") && values.count("R1") && values.count("E2") && values.count("R2") && values.count("R3")) {
            require(values.size()==5 && requested.empty());
            double E1=get("E1"), R1=get("R1"), E2=get("E2"), R2=get("R2"), R3=get("R3");
            require(R1>0 && R2>0 && R3>0);
            double gsum=1/R1+1/R2+1/R3;
            double U=(E1/R1+E2/R2)/gsum;
            double I1=(E1-U)/R1, I2=(E2-U)/R2, I3=U/R3;
            return {"nodal_voltage","节点电压法：节点电压 U="+fmt(U)+" V，支路电流 I₁="+fmt(I1)+
                " A，I₂="+fmt(I2)+" A，负载电流 I₃="+fmt(I3)+" A（已核对 KCL）"};
        }
        require(values.size()==5 && requested.empty());
        double G1=get("G1"), G2=get("G2"), G12=get("G12"), I1=get("I1"), I2=get("I2");
        require(G1>=0 && G2>=0 && G12>=0);
        double a11=G1+G12, a22=G2+G12, det=a11*a22-G12*G12;
        require(det>1e-12);
        double U1=(I1*a22+I2*G12)/det, U2=(I1*G12+I2*a11)/det, I12=G12*(U1-U2);
        return {"nodal_voltage","二节点电压法：U₁="+fmt(U1)+" V，U₂="+fmt(U2)+" V，互连支路电流 I₁₂="+fmt(I12)+" A"};
    }
    if (coulomb) {
        require(values.size()==3 && accepts("F"));
        double q1=get("q1"), q2=get("q2"), r=get("r");
        require(r>0);
        double F=9e9*std::abs(q1*q2)/(r*r);
        string dir=(q1==0 || q2==0) ? "" : ((q1>0)==(q2>0) ? "（同号相斥）" : "（异号相吸）");
        return {"coulomb","真空点电荷库仑力 F=k|q₁q₂|/r²="+fmt(F)+" N"+dir};
    }
    if (lorentz) {
        require(values.size()==4 && (accepts("r") || accepts("T")));
        double m=get("m"), v=get("v"), q=get("q"), B=get("B");
        require(m>0 && v>0 && q!=0 && B>0);
        double r=m*v/(std::abs(q)*B);
        double T=2*std::acos(-1.0)*m/(std::abs(q)*B);
        return {"lorentz","垂直射入匀强磁场：轨道半径 r=mv/(|q|B)="+fmt(r)+" m，周期 T=2πm/(|q|B)="+fmt(T)+" s"};
    }
    if (induction) {
        require(values.size()==3 && accepts("E"));
        double n=get("n"), dPhi=get("dPhi"), dt=get("dt");
        require(n>0 && dt>0);
        return {"induction","法拉第电磁感应定律：平均感应电动势 E=n|ΔΦ/Δt|="+fmt(n*std::abs(dPhi)/dt)+" V"};
    }
    if (cutting) {
        require(values.size()==(values.count("theta") ? 4u : 3u) && accepts("E"));
        double B=get("B"), L=get("L"), v=get("v");
        double theta=values.count("theta") ? get("theta") : 90.0;
        require(B>0 && L>0 && v>=0 && theta>0 && theta<180);
        double E=B*L*v*std::sin(theta*std::acos(-1.0)/180);
        return {"cutting_emf","导体切割磁感线：E=BLv sinθ="+fmt(E)+" V"};
    }
    if (deflect) {
        require(values.size()==4 && (accepts("y") || accepts("tan")));
        double U1=get("U1"), U2=get("U2"), L=get("L"), d=get("d");
        require(U1>0 && L>0 && d>0);
        double y=U2*L*L/(4*U1*d), tanT=U2*L/(2*U1*d);
        return {"electric_deflection","先经 U₁ 加速再垂直射入偏转电场（与比荷无关）：偏转位移 y=U₂L²/(4U₁d)="+
            fmt(y)+" m，偏转角正切 tanθ="+fmt(tanT)};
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
    if (values.size()==3 && values.count("v0") && values.count("a") && values.count("t")) {
        double v0=get("v0"), a=get("a"), t=get("t");
        require(t>=0);
        if (dispTag || requested=="x") {
            return {"displacement","位移 x=v₀t+at²/2="+fmt(v0*t+0.5*a*t*t)+" m，末速度 v="+fmt(v0+a*t)+" m/s"};
        }
        require(accepts("v"));
        return {"velocity","v=v₀+at=" + fmt(v0+a*t) + " m/s"};
    }
    if (values.size()==3 && values.count("v0") && values.count("v")) {
        double v0=get("v0"), v=get("v");
        if (values.count("a") && accepts("x")) {
            double a=get("a");
            require(a!=0);
            return {"displacement","由 v²−v₀²=2ax，位移 x="+fmt((v*v-v0*v0)/(2*a))+" m"};
        }
        if (values.count("x") && accepts("a")) {
            double x=get("x");
            require(x!=0);
            return {"kinematics","由 v²−v₀²=2ax，加速度 a="+fmt((v*v-v0*v0)/(2*x))+" m/s²"};
        }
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

Solution chemistryExtra(string s) {
    if (s.find("浓度")==0) {
        strip(s,"浓度"); strip(s,":");
        string req;
        auto m=parameters(s,req);
        require(m.size()==2);
        if (m.count("n") && m.count("V") && (req.empty() || req=="c")) {
            require(m.at("n")>=0 && m.at("V")>0);
            return {"concentration","体积用 L，c=n/V="+fmt(m.at("n")/m.at("V"))+" mol/L"};
        }
        if (m.count("c") && m.count("V") && (req.empty() || req=="n")) {
            require(m.at("c")>=0 && m.at("V")>0);
            return {"concentration","体积用 L，n=cV="+fmt(m.at("c")*m.at("V"))+" mol"};
        }
        if (m.count("n") && m.count("c") && (req.empty() || req=="V")) {
            require(m.at("n")>=0 && m.at("c")>0);
            return {"concentration","V=n/c="+fmt(m.at("n")/m.at("c"))+" L"};
        }
        return {};
    }
    if (s.find("稀释")==0) {
        strip(s,"稀释"); strip(s,":");
        string req;
        auto m=parameters(s,req);
        require(m.size()==3);
        for (const auto &kv : m) require(kv.second>0);
        if (m.count("c1") && m.count("V1") && m.count("V2") && (req.empty() || req=="c2"))
            return {"dilution","溶质守恒 c₁V₁=c₂V₂（体积单位一致），c₂="+fmt(m.at("c1")*m.at("V1")/m.at("V2"))+" mol/L"};
        if (m.count("c1") && m.count("c2") && m.count("V2") && (req.empty() || req=="V1"))
            return {"dilution","溶质守恒 c₁V₁=c₂V₂，V₁="+fmt(m.at("c2")*m.at("V2")/m.at("c1"))};
        if (m.count("c1") && m.count("V1") && m.count("c2") && (req.empty() || req=="V2"))
            return {"dilution","溶质守恒 c₁V₁=c₂V₂，V₂="+fmt(m.at("c1")*m.at("V1")/m.at("c2"))};
        return {};
    }
    if (s.find("标况")==0) {
        strip(s,"标况"); strip(s,":");
        string req;
        auto m=parameters(s,req);
        require(m.size()==1);
        if (m.count("n") && (req.empty() || req=="V")) {
            require(m.at("n")>=0);
            return {"stp_gas","标准状况（0 ℃、101 kPa）气体 V=22.4n="+fmt(22.4*m.at("n"))+" L"};
        }
        if (m.count("V") && (req.empty() || req=="n")) {
            require(m.at("V")>=0);
            return {"stp_gas","标准状况（0 ℃、101 kPa）气体 n=V/22.4="+fmt(m.at("V")/22.4)+" mol"};
        }
        return {};
    }
    if (s.find("pH")==0 || s.find("ph")==0) {
        strip(s,"pH"); strip(s,"ph"); strip(s,":");
        string req;
        auto m=parameters(s,req);
        require(m.size()==1);
        if (m.count("H")) {
            double h=m.at("H");
            require(h>0 && h<=10);
            return {"ph","pH=−lg c(H⁺)="+fmt(-std::log10(h))};
        }
        if (m.count("OH")) {
            double oh=m.at("OH");
            require(oh>0 && oh<=10);
            return {"ph","25 ℃ 下 pOH=−lg c(OH⁻)="+fmt(-std::log10(oh))+"，pH=14−pOH="+fmt(14+std::log10(oh))};
        }
        if (m.count("pH")) {
            double v=m.at("pH");
            require(v>=0 && v<=14);
            return {"ph","c(H⁺)=10^(-pH)="+fmt(std::pow(10.0,-v))+" mol/L"};
        }
        return {};
    }
    if (s.find("平衡")==0) {
        strip(s,"平衡"); strip(s,":");
        string req;
        auto m=parameters(s,req);
        require(req.empty() && m.count("A") && m.count("x"));
        double A0=m.at("A"), x=m.at("x");
        bool hasB=m.count("B")>0;
        size_t used = 2 + (hasB ? 1u : 0u) + m.count("a") + m.count("b") + m.count("c") + m.count("V");
        require(used == m.size() && (!m.count("b") || hasB));
        double B0=hasB ? m.at("B") : 0;
        double a=m.count("a") ? m.at("a") : 1;
        double b=m.count("b") ? m.at("b") : (hasB ? 1 : 0);
        double c=m.count("c") ? m.at("c") : 2;
        double V=m.count("V") ? m.at("V") : 1;
        require(A0>0 && x>0 && V>0 && a>=1 && a<=6 && std::floor(a)==a &&
                c>=1 && c<=6 && std::floor(c)==c && (!hasB || (B0>0 && b>=1 && b<=6 && std::floor(b)==b)));
        double eqA=(A0-a*x)/V, eqB=hasB ? (B0-b*x)/V : 1.0, eqC=(c*x)/V;
        require(eqA>0 && (!hasB || eqB>0) && eqC>0);
        double K=std::pow(eqC,c)/(std::pow(eqA,a)*(hasB ? std::pow(eqB,b) : 1.0));
        double alphaA=100.0*(a*x)/A0;
        string out="平衡浓度 c(A)="+fmt(eqA)+" mol/L";
        if (hasB) out+="，c(B)="+fmt(eqB)+" mol/L";
        out+="，c(C)="+fmt(eqC)+" mol/L，A 转化率 α="+fmt(alphaA)+"%，平衡常数 K="+fmt(K);
        return {"equilibrium",out};
    }
    return {};
}

Solution pedigree(string s) {
    strip(s,"系谱"); strip(s,":");
    require(!s.empty());
    // 5 candidate single-gene Mendelian modes: AR, AD, XR, XD, Y
    bool ok[5]={true,true,true,true,true};
    const char *names[5]={"常染色体隐性","常染色体显性","伴X隐性","伴X显性","伴Y"};
    replaceAll(s,",",";");
    size_t pos=0;
    int rules=0;
    while (pos<s.size()) {
        size_t end=s.find(';',pos);
        string tok=s.substr(pos,end==string::npos ? string::npos : end-pos);
        require(!tok.empty());
        if (tok=="双亲正常生患病女" || tok=="父母正常生患女" || tok=="父正母正女患") {
            ok[1]=ok[2]=ok[3]=ok[4]=false;
        } else if (tok=="双亲正常生患病男" || tok=="父母正常生患男" || tok=="父正母正子患") {
            ok[1]=ok[3]=ok[4]=false;
        } else if (tok=="双亲患病生正常女" || tok=="父母患病生正常女" || tok=="父患母患女正") {
            ok[0]=ok[2]=ok[3]=ok[4]=false;
        } else if (tok=="双亲患病生正常男" || tok=="父母患病生正常男" || tok=="父患母患子正") {
            ok[0]=ok[2]=ok[4]=false;
        } else if (tok=="女患父正" || tok=="女患子正" || tok=="母患子正") {
            ok[2]=false; ok[4]=false;
        } else if (tok=="男患母正" || tok=="父患女正" || tok=="男患女正") {
            ok[3]=false;
        } else if (tok=="父正子患" || tok=="父患子正" || tok=="有女患") {
            ok[4]=false;
        } else {
            throw Invalid{};
        }
        ++rules;
        if (end==string::npos) break;
        pos=end+1;
    }
    require(rules>0);
    string kept;
    int n=0;
    for (int i=0;i<5;++i) if (ok[i]) {
        if (!kept.empty()) kept+="、";
        kept+=names[i];
        ++n;
    }
    if (!n) return {"pedigree","所给家系特征在单基因完全显性条件下相互矛盾，请核查是否含基因突变或非孟德尔遗传。"};
    return {"pedigree",n==1 ? "按单基因孟德尔遗传排除法，必为"+kept+"遗传。"
                            : "按单基因孟德尔遗传排除法，可能为"+kept+"遗传（需更多家系信息进一步排除）。"};
}

Solution bioData(string s) {
    if (s.find("统计")==0) {
        strip(s,"统计"); strip(s,":");
        std::vector<double> xs;
        size_t p=0;
        while (p<s.size()) {
            require(xs.size()<100);
            xs.push_back(signedNumber(s,p));
            if (p<s.size()) { require(s[p++]==',' && p<s.size()); }
        }
        require(xs.size()>=2);
        double sum=0, lo=xs[0], hi=xs[0];
        for (double v : xs) { sum+=v; lo=std::min(lo,v); hi=std::max(hi,v); }
        double mean=sum/double(xs.size()), ss=0;
        for (double v : xs) { double d=v-mean; ss+=d*d; }
        double sdPop=std::sqrt(ss/double(xs.size()));
        double sdSam=std::sqrt(ss/double(xs.size()-1));
        return {"statistics","样本量 n="+std::to_string(xs.size())+"，均值="+fmt(mean)+
            "，样本标准差 s="+fmt(sdSam)+"，总体标准差 σ="+fmt(sdPop)+"，极差="+fmt(hi-lo)};
    }
    if (s.find("标记重捕")==0) {
        strip(s,"标记重捕"); strip(s,":");
        string req;
        auto m=parameters(s,req);
        require((req.empty() || req=="N") && m.size()==3 && m.count("M") && m.count("n") && m.count("m"));
        double M=m.at("M"), n=m.at("n"), rec=m.at("m");
        require(M>0 && n>0 && rec>0 && rec<=M && rec<=n);
        return {"mark_recapture","种群封闭且充分混合时，估计种群数量 N=M·n/m="+fmt(M*n/rec)};
    }
    if (s.find("光合")==0) {
        strip(s,"光合"); strip(s,":");
        string req;
        auto m=parameters(s,req);
        require(m.size()==2);
        if (m.count("净") && m.count("呼吸"))
            return {"photosynthesis","总光合速率=净光合+呼吸="+fmt(m.at("净")+m.at("呼吸"))};
        if (m.count("总") && m.count("呼吸"))
            return {"photosynthesis","净光合速率=总光合−呼吸="+fmt(m.at("总")-m.at("呼吸"))};
        if (m.count("总") && m.count("净"))
            return {"photosynthesis","呼吸速率=总光合−净光合="+fmt(m.at("总")-m.at("净"))};
        return {};
    }
    strip(s,"能量传递"); strip(s,":");
    string req;
    auto m=parameters(s,req);
    require(req.empty() && m.size()==2 && m.count("前") && m.count("后"));
    double prev=m.at("前"), next=m.at("后");
    require(prev>0 && next>=0 && next<=prev);
    return {"energy_transfer","相邻营养级能量传递效率=后一营养级同化量/前一营养级同化量="+fmt(100.0*next/prev)+"%"};
}

Solution genetics(string s) {
    if (s.find("系谱")==0) return pedigree(s);
    if (s.find("统计")==0 || s.find("标记重捕")==0 || s.find("光合")==0 || s.find("能量传递")==0)
        return bioData(s);
    strip(s,"杂交"); strip(s,":");
    replaceAll(s,"^","");
    auto sep=s.find_first_of("*x");
    if (sep!=string::npos && s.find('Y')!=string::npos) {
        string p1=s.substr(0,sep), p2=s.substr(sep+1);
        auto isFemale=[](const string &g) {
            return g.size()==4 && g[0]=='X' && g[2]=='X' &&
                   ((g[1]>='A' && g[1]<='Z') || (g[1]>='a' && g[1]<='z')) &&
                   ((g[3]>='A' && g[3]<='Z') || (g[3]>='a' && g[3]<='z')) &&
                   (g[1]|32)==(g[3]|32);
        };
        auto isMale=[](const string &g) {
            return g.size()==3 && g[0]=='X' && g[2]=='Y' &&
                   ((g[1]>='A' && g[1]<='Z') || (g[1]>='a' && g[1]<='z'));
        };
        if (isMale(p1) && isFemale(p2)) std::swap(p1,p2);
        require(isFemale(p1) && isMale(p2) && (p1[1]|32)==(p2[1]|32));
        char up=char(p1[1] & ~32);
        char fg[2]={p1[1],p1[3]};
        char mg[2]={p2[1],'Y'};
        std::map<string,int> counts;
        for (int i=0;i<2;++i) for (int j=0;j<2;++j) {
            string child;
            if (mg[j]=='Y') {
                child=string("X")+fg[i]+"Y";
            } else {
                char a=fg[i], b=mg[j];
                if (a>b) std::swap(a,b);
                child=string("X")+a+"X"+b;
            }
            ++counts[child];
        }
        string out="按伴X染色体遗传（"+string(1,up)+" 对 "+char(up+32)+" 完全显性），子代基因型：";
        bool first=true;
        for (const auto &kv : counts) {
            if (!first) out+="，";
            first=false;
            out+=kv.first+" "+std::to_string(kv.second*25)+"%";
        }
        return {"x_linked",out+"。"};
    }
    if (s.size()==9 && (s[4]=='*' || s[4]=='x')) {
        auto upper=[](char c) {
            if (c>='a' && c<='z') c=char(c-('a'-'A'));
            require(c>='A' && c<='Z');
            return c;
        };
        char A=upper(s[0]), a=char(A+32), B=upper(s[2]), b=char(B+32);
        require(A!=B);
        auto okLocus=[](char c, char U, char L) { return c==U || c==L; };
        require(okLocus(s[1],A,a) && okLocus(s[3],B,b) &&
                okLocus(s[5],A,a) && okLocus(s[6],A,a) &&
                okLocus(s[7],B,b) && okLocus(s[8],B,b));
        int phen[4]={0,0,0,0}; // A_B_, A_bb, aaB_, aabb
        std::map<string,int> geno;
        for (int i=0;i<2;++i) for (int j=0;j<2;++j) for (int k=0;k<2;++k) for (int l=0;l<2;++l) {
            char a1=s[i], a2=s[5+k], b1=s[2+j], b2=s[7+l];
            if (a1>a2) std::swap(a1,a2);
            if (b1>b2) std::swap(b1,b2);
            string g; g+=a1; g+=a2; g+=b1; g+=b2;
            ++geno[g];
            int idx=((a1==a && a2==a) ? 2 : 0) + ((b1==b && b2==b) ? 1 : 0);
            ++phen[idx];
        }
        int gdiv=0;
        for (int v : phen) gdiv=std::gcd(gdiv,v);
        string out="两对基因独立遗传且完全显性，子代表型比（"+string(1,A)+"_"+B+"_:"+A+"_"+b+b+":"+
            a+a+B+"_:"+a+a+b+b+"）=";
        for (int i=0;i<4;++i) {
            if (i) out+=":";
            out+=std::to_string(phen[i]/gdiv);
        }
        out+="（共 "+std::to_string(geno.size())+" 种基因型，纯合子占 "+
            fmt(100.0*(geno[string({A,A,B,B})]+geno[string({A,A,b,b})]+
                       geno[string({a,a,B,B})]+geno[string({a,a,b,b})])/16.0)+"%）。";
        return {"dihybrid",out};
    }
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
        if (mode=="chemistry") {
            replaceAll(s,"²⁺","^2+"); replaceAll(s,"³⁺","^3+");
            replaceAll(s,"²⁻","^2-"); replaceAll(s,"³⁻","^3-");
            replaceAll(s,"⁺","^+"); replaceAll(s,"⁻","^-");
            replaceAll(s,"⇌","=");
        }
        replaceAll(s,"²","^2"); replaceAll(s,"＋","+"); replaceAll(s,"？","?");
        replaceAll(s,"³","^3"); replaceAll(s,"；",";");
        replaceAll(s," ",""); replaceAll(s,"\t","");
        if (mode=="math" || mode=="general") {
            strip(s,"解方程"); strip(s,"计算");
            strip(s,":");
            if (s.find("求导")==0) return derivative(s);
            if (s.find("排列")==0 || s.find("组合")==0 || s.find("A(")==0 || s.find("C(")==0 ||
                s.find("二项分布")==0 || s.find("条件概率")==0) return combinatorics(s);
            if (s.find("两点")==0 || s.find("点到直线")==0 || s.find("椭圆")==0 || s.find("双曲线")==0)
                return geometry(s);
            if (s.find("点积")==0 || s.find("数量积")==0 || s.find("向量")==0 ||
                s.find("·")!=string::npos) return dotProduct(s);
            if (s.find(';')!=string::npos) return linearSystem(s);
            if (s.find("等差")==0 || s.find("等比")==0) return sequence(s);
            replaceAll(s,"π","pi"); replaceAll(s,"°","deg"); replaceAll(s,"度","deg");
            replaceAll(s,"√(","sqrt(");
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
            if (s.find("浓度")==0 || s.find("稀释")==0 || s.find("标况")==0 ||
                s.find("pH")==0 || s.find("ph")==0 || s.find("平衡")==0) {
                return chemistryExtra(s);
            }
            strip(s,"配平"); strip(s,":");
            replaceAll(s,"→","="); replaceAll(s,"->","=");
            return balance(s);
        }
        if (mode=="biology") return genetics(s);
    } catch (const Invalid &) {}
    return {};
}
