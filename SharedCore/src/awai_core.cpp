#include "awai_core.h"
#include "sqlite_embed.h"
#include "solvers.h"

#include <algorithm>
#include <cstdlib>
#include <cstring>
#include <iomanip>
#include <locale>
#include <mutex>
#include <sstream>
#include <string>
#include <vector>

namespace {
using std::string;
std::mutex knowledgeLock;

char *copy(const string &s) {
    char *p = static_cast<char *>(std::malloc(s.size() + 1));
    if (p) std::memcpy(p, s.c_str(), s.size() + 1);
    return p;
}

// Only internal labels and verified UTF-8 strings are exposed to callers.
string quote(const string &s) {
    string result = "\"";
    for (unsigned char c : s) {
        if (c == '"' || c == '\\') result += '\\';
        if (c < 32) {
            const char *hex = "0123456789abcdef";
            result += "\\u00";
            result += hex[c >> 4];
            result += hex[c & 15];
        } else result += char(c);
    }
    return result + '"';
}

string response(const Solution &r) {
    if (r.answer.empty()) {
        return R"({"ok":false,"answer":"","tool":"none","error":)" +
               quote(r.tool.empty() ? "unsupported_input" : r.tool) + "}";
    }
    return R"({"ok":true,"tool":)" + quote(r.tool) + ",\"answer\":" + quote(r.answer) + "}";
}

string modeFor(const char *mode) {
    if (!mode) return {};
    const char *names[][2] = {
        {"math", "数学"}, {"physics", "物理"}, {"chemistry", "化学"},
        {"biology", "生物"}, {"general", "通用"}
    };
    for (const auto &row : names)
        if (!std::strcmp(row[0],mode) || !std::strcmp(row[1],mode)) return row[0];
    return {};
}

// Parse Unicode scalar values. A byte n-gram can split a Chinese character.
bool split(const string &s, std::vector<string> &tokens) {
    string previous, word;
    auto flush = [&] {
        if (!word.empty()) tokens.push_back(word);
        word.clear();
    };
    for (size_t pos = 0; pos < s.size();) {
        const size_t start = pos;
        unsigned c = static_cast<unsigned char>(s[pos++]);
        if (c < 128) {
            previous.clear();
            if (c >= 'A' && c <= 'Z') c += 'a'-'A';
            if ((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9')) word += char(c);
            else flush();
            continue;
        }
        flush();
        if (c < 194 || c > 244) return false;
        int n = c < 224 ? 1 : (c < 240 ? 2 : 3);
        c &= (1u << (6 - n)) - 1;
        for (int j = 0; j < n; ++j) {
            if (pos == s.size()) return false;
            unsigned next = static_cast<unsigned char>(s[pos++]);
            if ((next & 192) != 128) return false;
            c = (c << 6) | (next & 63);
        }
        if ((n == 2 && c < 2048) || (n == 3 && c < 65536) ||
            (c >= 0xd800 && c <= 0xdfff) || c > 0x10ffff) return false;
        if ((c >= 0x3400 && c <= 0x9fff) || (c >= 0x20000 && c <= 0x323af)) {
            const string current = s.substr(start, pos-start);
            if (!previous.empty()) tokens.push_back(previous + current);
            previous = current;
        } else previous.clear();
    }
    flush();
    return true;
}

bool isQueryToken(const string &t) {
    if (t.empty()) return false;
    bool ascii = true;
    int letters = 0;
    for (unsigned char c : t) {
        if (c >= 128) { ascii = false; break; }
        if (c >= 'a' && c <= 'z') ++letters;
    }
    if (!ascii) return true;
    // Reject pure numbers ("3", "11"), single variables ("x"), and algebraic
    // monomials ("2x", "5x") that pollute OR queries, while keeping domain terms
    // such as "dna", "atp", "ph", "h2o", "co2", "nacl", "sin", "3sigma".
    return t.size() >= 2 && ((t[0] >= 'a' && t[0] <= 'z') || letters >= 2);
}

string tokenize(const string &s, bool query=false) {
    std::vector<string> tokens;
    if (!split(s,tokens)) return {};
    string result;
    if (query) {
        tokens.erase(std::remove_if(tokens.begin(), tokens.end(),
            [](const string &t) { return !isQueryToken(t); }), tokens.end());
        std::sort(tokens.begin(),tokens.end());
        tokens.erase(std::unique(tokens.begin(),tokens.end()),tokens.end());
        if (tokens.size() > 64) tokens.resize(64);
    }
    for (const auto &t : tokens) {
        if (!result.empty()) result += query ? " OR " : " ";
        result += query ? quote(t) : t;
    }
    return result;
}

struct Example { const char *mode, *text; };
constexpr Example examples[] = {
    {"math","高中数学函数图像与二次函数。y=ax²+bx+c 的对称轴是 x=-b/(2a)，其中 a≠0。"},
    {"math","一元二次方程的判别式 Δ=b²-4ac。Δ<0 时无实根。"},
    {"math","等差数列前 n 项和等于 n(a₁+aₙ)/2。"},
    {"physics","牛顿第二定律 F=ma，合外力等于质量乘加速度，适用于惯性参考系。"},
    {"physics","匀变速直线运动的位移 x=v₀t+at²/2，速度 v=v₀+at。"},
    {"physics","欧姆定律 U=IR，用于给定温度下满足线性伏安关系的导体。"},
    {"chemistry","化学方程式配平须使反应前后各元素的原子总数相等。离子反应还须满足电荷守恒。"},
    {"chemistry","物质的量 n=m/M，质量 m 和摩尔质量 M 需采用一致的质量单位。"},
    {"chemistry","化学平衡是动态平衡，正逆反应速率相等，反应物和生成物浓度保持不变。"},
    {"biology","孟德尔分离定律。杂合子产生配子时，一对等位基因彼此分离，分别进入不同配子。"},
    {"biology","光合作用的光反应在叶绿体类囊体薄膜上进行，碳同化在叶绿体基质中进行。"},
    {"biology","有氧呼吸中，真核细胞的糖酵解发生在细胞质基质中。"}
};

string ranked(const AwaiHit *hits, int count, const std::vector<string> &docs) {
    std::ostringstream os;
    os.imbue(std::locale::classic());
    os << '[' << std::setprecision(12);
    for (int i = 0; i < count; ++i) {
        if (i) os << ',';
        os << "{\"row\":" << hits[i].row << ",\"bm25\":" << hits[i].score
           << ",\"text\":" << quote(docs.at(hits[i].row-1)) << '}';
    }
    os << ']';
    return os.str();
}

int rank(const std::vector<string> &docs, const string &match, AwaiHit *hits, int limit) {
    std::vector<const char *> refs;
    for (const auto &s : docs) refs.push_back(s.c_str());
    return awai_db_rank(refs.data(), static_cast<int>(refs.size()), match.c_str(), hits, limit);
}

string probe() {
    const std::vector<string> raw = {"高中数学函数图像", "高中 数学 函数 图像"};
    const std::vector<string> indexed = {tokenize(raw[0]),tokenize(raw[1])};
    AwaiHit before[2], after[2];
    int a = rank(raw, "\"函数\"", before, 2);
    int b = rank(indexed, tokenize("函数",true), after, 2);
    bool fts = awai_db_fts5() != 0;
    bool ok = fts && a == 1 && before[0].row == 2 && b == 2 &&
              after[0].row != after[1].row && after[0].score <= after[1].score;
    std::ostringstream os;
    os << "{\"ok\":" << (ok ? "true" : "false")
       << ",\"version\":" << quote(awai_db_version())
       << ",\"fts5\":" << (fts ? "true" : "false")
       << ",\"tokenizer\":\"unicode61\",\"query\":\"函数\""
       << ",\"original\":" << ranked(before,a,raw)
       << ",\"pretokenized\":" << ranked(after,b,indexed)
       << ",\"raw_count\":" << a << ",\"bigram_count\":" << b << "}";
    return os.str();
}

string searchKnowledge(const string &mode, const string &chapter, const string &s) {
    const string match = tokenize(s,true);
    if (match.empty()) return response({"no_search_terms",{}});
    AwaiCard external[3];
    int found;
    {
        std::lock_guard<std::mutex> lock(knowledgeLock);
        found = awai_db_query(mode.c_str(),chapter.c_str(),match.c_str(),external);
        if (found < 0) awai_db_deactivate();
    }
    if (found > 0) {
        std::ostringstream os;
        os.imbue(std::locale::classic());
        os << "{\"ok\":true,\"tool\":\"fts5\",\"source\":\"external\",\"answer\":"
           << quote(external[0].text) << ",\"hits\":[";
        for (int i=0; i<found; ++i) {
            if (i) os << ',';
            os << "{\"row\":" << external[i].hit.row << ",\"bm25\":" << external[i].hit.score;
            if (external[i].chapter[0]) os << ",\"chapter\":" << quote(external[i].chapter);
            os << ",\"text\":" << quote(external[i].text) << "}";
        }
        return os.str()+"]}";
    }
    if (!chapter.empty()) {
        return R"({"ok":false,"source":"external","tool":"fts5","answer":"","hits":[]})";
    }
    std::vector<string> text, indexed;
    for (auto &doc : examples) {
        if (mode != "general" && mode != doc.mode) continue;
        text.emplace_back(doc.text);
        indexed.emplace_back(tokenize(doc.text));
    }
    AwaiHit hits[3];
    int n = rank(indexed, match, hits, 3);
    if (n < 0) return response({"sqlite_error",{}});
    std::ostringstream os;
    os << "{\"ok\":" << (n ? "true" : "false") << ",\"source\":\"builtin\",\"tool\":\"fts5\",\"answer\":"
       << quote(n ? text.at(hits[0].row - 1) : "") << ",\"hits\":" << ranked(hits,n,text) << "}";
    return os.str();
}

char *run(const char *mode, const char *input, bool lookup) {
    try {
        if (!mode || !input || !*input || std::strlen(input)>4096)
            return copy(response({"invalid_input",{}}));
        string raw(mode), chapter;
        if (lookup) {
            auto slash = raw.find('/');
            if (slash != string::npos) {
                chapter = raw.substr(slash + 1);
                raw = raw.substr(0, slash);
                if (chapter.size() > 128) return copy(response({"invalid_input",{}}));
            }
        }
        string m = modeFor(raw.c_str());
        if (m.empty()) return copy(response({"invalid_input",{}}));
        return copy(lookup ? searchKnowledge(m,chapter,input) : response(solve(m,input)));
    } catch (...) { return nullptr; }
}
}

extern "C" char *awai_solve(const char *mode, const char *input) { return run(mode,input,false); }
extern "C" char *awai_search(const char *mode, const char *query) { return run(mode,query,true); }
extern "C" char *awai_probe_sqlite(void) {
    try { return copy(probe()); } catch (...) { return nullptr; }
}
extern "C" void awai_free(char *p) { std::free(p); }

extern "C" char *awai_open_knowledge(const char *path) {
    try {
        std::lock_guard<std::mutex> lock(knowledgeLock);
        int count = path && *path ? awai_db_activate(path) : -1;
        if (count < 1) return copy(response({"invalid_knowledge",{}}));
        return copy("{\"ok\":true,\"readonly\":true,\"count\":"+std::to_string(count)+"}");
    } catch (...) { return nullptr; }
}

extern "C" void awai_close_knowledge(void) {
    std::lock_guard<std::mutex> lock(knowledgeLock);
    awai_db_deactivate();
}

extern "C" char *awai_index_terms(const char *text) {
    try {
        if (!text || std::strlen(text)>4096) return copy(response({"invalid_input",{}}));
        return copy(response({"bigrams",tokenize(text)}));
    } catch (...) { return nullptr; }
}
