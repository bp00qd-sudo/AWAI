#include "solvers.h"

#include <algorithm>
#include <cstdint>
#include <map>
#include <numeric>
#include <set>
#include <vector>

namespace {
using std::string;
using Int = std::int64_t;
using Elements = std::map<string,Int>;

struct Reject {};
void require(bool x) { if (!x) throw Reject{}; }

// Reducing every operation and bounding each operand to 10^9 makes the
// intermediate sum of two products fit into a signed 64-bit integer.
constexpr Int limit = 1000000000;
struct Fraction {
    Int n, d;
    Fraction(Int num=0, Int den=1) {
        require(den != 0);
        Int g = std::gcd(num,den);
        if (den<0) g=-g;
        n=num/g; d=den/g;
        require(n>=-limit && n<=limit && d<=limit);
    }
    Fraction operator*(Fraction x) const { return {n*x.n,d*x.d}; }
    Fraction operator/(Fraction x) const { return {n*x.d,d*x.n}; }
    Fraction operator-(Fraction x) const { return {n*x.d-x.n*d,d*x.d}; }
};

bool known(const string &atom) {
    static const string names =
        " H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn "
        "Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce "
        "Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn "
        "Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr Rf Db Sg Bh Hs Mt Ds Rg Cn Nh Fl "
        "Mc Lv Ts Og ";
    return names.find(" "+atom+" ") != string::npos;
}

Int amount(const string &s, size_t &p) {
    if (s[p]<'0' || s[p]>'9') return 1;
    require(s[p]!='0');
    Int x=0;
    while (s[p]>='0' && s[p]<='9') {
        x=x*10+s[p++]-'0';
        require(x<=9999);
    }
    return x;
}

Elements parse(const string &s, size_t &p, int depth=0) {
    require(depth<=6);
    Elements result;
    while (p<s.size() && s[p]!=')' && (depth>0 || (s[p]!='+' && s[p]!='=' && s[p]!='^'))) {
        Elements group;
        if (s[p]=='(') {
            ++p;
            group=parse(s,p,depth+1);
            require(s[p]==')');
            ++p;
        } else {
            require(s[p]>='A' && s[p]<='Z');
            size_t start=p++;
            if (s[p]>='a' && s[p]<='z') ++p;
            const auto atom=s.substr(start,p-start);
            require(known(atom));
            group[atom]=1;
        }
        Int times=amount(s,p);
        for (const auto &kv : group) {
            result[kv.first]+=kv.second*times;
            require(result[kv.first]<=100000);
        }
    }
    require(!result.empty());
    return result;
}

Int parseCharge(const string &s, size_t &p) {
    if (p >= s.size() || s[p] != '^') return 0;
    ++p;
    Int mag = 1;
    if (p < s.size() && s[p] >= '0' && s[p] <= '9') {
        require(s[p] != '0');
        mag = s[p++] - '0';
        require(p < s.size() && (s[p] == '+' || s[p] == '-'));
    }
    require(p < s.size() && (s[p] == '+' || s[p] == '-'));
    char sign = s[p++];
    return sign == '+' ? mag : -mag;
}

struct Species {
    string formula;
    Elements atoms;
    Int charge = 0;
};

Species parseSpecies(const string &s, size_t &p) {
    size_t start = p;
    Species sp;
    if (p + 3 <= s.size() && s.compare(p, 3, "e^-") == 0) {
        p += 3;
        sp.formula = "e^-";
        sp.charge = -1;
        return sp;
    }
    sp.atoms = parse(s, p);
    sp.charge = parseCharge(s, p);
    sp.formula = s.substr(start, p - start);
    require(!sp.formula.empty());
    return sp;
}

using Row=std::vector<Fraction>;
using Matrix=std::vector<Row>;

// A unique ratio exists exactly when the conservation matrix has nullity 1.
// The last coefficient can then be fixed to one for any positive solution.
std::vector<Int> coefficients(Matrix m, size_t n) {
    require(m.size()>=n-1);
    for (size_t j=0;j<n-1;++j) {
        size_t pivot=j;
        while (pivot<m.size() && !m[pivot][j].n) ++pivot;
        require(pivot<m.size());
        std::swap(m[j],m[pivot]);
        const Fraction f=m[j][j];
        for (size_t k=j;k<n;++k) m[j][k]=m[j][k]/f;
        for (size_t i=0;i<m.size();++i) {
            if (i==j) continue;
            const Fraction v=m[i][j];
            if (v.n) for (size_t k=j;k<n;++k) m[i][k]=m[i][k]-v*m[j][k];
        }
    }
    for (size_t i=n-1;i<m.size();++i) require(!m[i].back().n);
    Int scale=1;
    for (size_t i=0;i<n-1;++i) {
        Fraction f=m[i].back();
        require(f.n<0);
        scale=(scale/std::gcd(scale,f.d))*f.d;
        require(scale<=limit);
    }
    std::vector<Int> result;
    for (size_t i=0;i<n-1;++i) {
        auto f=m[i].back();
        result.push_back(-f.n*(scale/f.d));
        require(result.back()<=limit);
    }
    result.push_back(scale);
    return result;
}
}

Solution balance(const string &s) {
    try {
        std::vector<Species> parts;
        std::set<string> elements;
        size_t p=0, left=0;
        bool hasCharge=false;
        require(!s.empty());
        for (;;) {
            require(parts.size()<12);
            parts.push_back(parseSpecies(s,p));
            if (parts.back().charge != 0) hasCharge = true;
            for (auto &item : parts.back().atoms) elements.insert(item.first);
            if (p == s.size()) break;
            if (s[p] == '=') {
                require(!left);
                left = parts.size();
                ++p;
            } else {
                require(s[p] == '+');
                ++p;
            }
            require(p < s.size());
        }
        require(left && parts.size()>left);
        size_t n=parts.size();
        Matrix matrix;
        for (auto &element : elements) {
            Row row;
            for (size_t j=0;j<n;++j)
                row.emplace_back((j<left ? 1 : -1)*parts[j].atoms[element]);
            matrix.push_back(row);
        }
        if (hasCharge) {
            Row chargeRow;
            for (size_t j=0;j<n;++j)
                chargeRow.emplace_back((j<left ? 1 : -1)*parts[j].charge);
            matrix.push_back(chargeRow);
        }
        const auto coeff=coefficients(matrix,n);
        for (auto &row : matrix) {
            Int total=0;
            for (size_t j=0;j<n;++j) total+=row[j].n*coeff[j];
            require(total==0);
        }
        string out;
        for (size_t j=0;j<n;++j) {
            if (j) out+=j==left ? " → " : " + ";
            if (coeff[j]!=1) out+=std::to_string(coeff[j]);
            out+=parts[j].formula;
        }
        return {"balance",out+(hasCharge ? "。已核对各元素原子数与电荷守恒。" : "。已核对各元素原子数守恒。")};
    } catch (const Reject &) { return {}; }
}

Solution molarMass(const string &formula) {
    try {
        // Tenths of a gram per mole, using common rounded school values.
        static const Elements mass={
            {"H",10},{"He",40},{"Li",70},{"Be",90},{"B",110},{"C",120},{"N",140},
            {"O",160},{"F",190},{"Ne",200},{"Na",230},{"Mg",240},{"Al",270},{"Si",280},
            {"P",310},{"S",320},{"Cl",355},{"Ar",400},{"K",390},{"Ca",400},{"Ti",480},
            {"Cr",520},{"Mn",550},{"Fe",560},{"Co",590},{"Ni",590},{"Cu",640},{"Zn",650},
            {"As",750},{"Br",800},{"Sr",880},{"Ag",1080},{"Sn",1190},{"I",1270},
            {"Ba",1370},{"Pt",1950},{"Au",1970},{"Hg",2010},{"Pb",2070}
        };
        size_t p=0;
        auto composition=parse(formula,p);
        require(p==formula.size());
        Int total=0;
        string terms;
        for (const auto &kv : composition) {
            require(mass.count(kv.first));
            auto m=mass.at(kv.first);
            total+=m*kv.second;
            if (!terms.empty()) terms+=" + ";
            terms+=std::to_string(m/10)+(m%10?".5":"")+"×"+std::to_string(kv.second);
        }
        return {"molar_mass","按常用高中近似原子量，M("+formula+")="+terms+"="+
            std::to_string(total/10)+(total%10?".5":"")+" g/mol"};
    } catch (const Reject &) { return {}; }
}
