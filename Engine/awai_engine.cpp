#include "awai_engine.h"
#include "llama.h"
#include "gguf.h"
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <exception>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <string>
#include <vector>
#ifdef __APPLE__
#include <os/proc.h>
#endif
#ifdef _WIN32
#include <io.h>
#else
#include <unistd.h>
#endif

namespace {
constexpr uint64_t MiB = 1024 * 1024;
constexpr int batchSize = 32;
thread_local char lastError[256] = {};
std::once_flag initialized;
std::mutex logMutex;
std::string loadLog;

void require(bool ok, const char *what) {
    if (!ok) throw std::runtime_error(what);
}

void setError(const char *what) {
    std::snprintf(lastError, sizeof lastError, "%s", what);
}

void logger(ggml_log_level, const char *text, void *) noexcept {
    try {
        std::lock_guard<std::mutex> lock(logMutex);
        if (text && loadLog.size() < 65536) loadLog.append(text, std::min<size_t>(std::strlen(text), 65536 - loadLog.size()));
    } catch (...) {}
}

void checkMemory() {
    require(awai_available() >= 64 * MiB, "可用内存不足 64 MiB，请缩短上下文或换小模型。");
}
} // namespace

const char *awai_error() { return lastError; }
const char *awai_load_log() { return loadLog.c_str(); }
uint64_t awai_available() {
#ifdef __APPLE__
    return os_proc_available_memory();
#else
    // Only used for desktop validation. Never invent a watch memory reading.
    return UINT64_MAX;
#endif
}

struct awai_engine {
    llama_model *model = nullptr;
    llama_context *ctx = nullptr;
    llama_batch_ext *batch = nullptr;
    llama_sampler *sampler = nullptr;
    llama_adapter_lora *adapter = nullptr;
    const llama_vocab *vocab = nullptr;
    std::vector<llama_token> tokens;
    std::string answer;
    awai_metrics m{};
    int capacity = 0, maxOutput = 0, answerStart = 0;
    uint64_t loadMin = UINT64_MAX;

    ~awai_engine() {
        if (sampler) llama_sampler_free(sampler);
        if (batch) llama_batch_ext_free(batch);
        if (ctx) llama_free(ctx);
        if (adapter) llama_adapter_lora_free(adapter);
        if (model) llama_model_free(model);
    }

    void detach() {
        llama_synchronize(ctx);
        if (adapter) {
            require(llama_set_adapters_lora(ctx, nullptr, 0, nullptr) == 0, "卸载 LoRA 失败。");
            llama_adapter_lora_free(adapter);
            adapter = nullptr;
        }
        llama_memory_clear(llama_get_memory(ctx), true);
        if (sampler) llama_sampler_free(sampler);
        sampler = nullptr;
        llama_batch_ext_clear(batch);
        tokens.clear();
        answer.clear();
        answerStart = 0;
        const auto threads = m.threads;
        m = {};
        m.threads = threads;
    }

    bool room() {
        const auto now = awai_available();
        m.available_min = std::min(m.available_min, now);
        return now >= 64 * MiB;
    }

    std::vector<llama_token> tokenize(const char *s) const {
        require(s && *s && std::strlen(s) <= 32768, "输入为空或过长。");
        std::vector<llama_token> ids(capacity);
        const int n = llama_tokenize(vocab, s, int(std::strlen(s)), ids.data(), capacity, false, true);
        require(n > 0 && n <= capacity, "题目超出上下文。请缩短题目或关闭知识补充。");
        ids.resize(n);
        return ids;
    }

    void append(llama_token id) {
        require(id >= 0 && id < llama_vocab_n_tokens(vocab), "无效的 token ID。");
        char piece[1024];
        const int n = llama_token_to_piece(vocab, id, piece, sizeof piece, 0, true);
        require(n >= 0, "无法解码文本片段。");
        if (m.thinking) {
            if (std::string(piece, n) == "</think>") {
                m.thinking = false;
                answerStart = int(tokens.size()) + 1;
            }
        } else {
            answer.append(piece, n);
        }
        tokens.push_back(id);
        ++m.generated;
    }

    bool hasRepetitionLoop() const {
        const int base = m.thinking ? m.input_count : answerStart;
        const int total = int(tokens.size());
        const int len = total - base;
        if (len < 8) return false;
        bool same = true;
        for (int i = 1; i < 8; ++i) {
            if (tokens[total - 1 - i] != tokens[total - 1]) { same = false; break; }
        }
        if (same) return true;
        for (int p = 2; p <= 32; ++p) {
            const int need = p <= 4 ? p * 5 : std::max(24, p * 3);
            if (len < need) continue;
            bool match = true;
            for (int i = 0; i < need - p; ++i) {
                if (tokens[total - 1 - i] != tokens[total - 1 - p - i]) { match = false; break; }
            }
            if (match) return true;
        }
        return false;
    }

    void configureSampler(int sampling, int count) {
        if (sampler) llama_sampler_free(sampler);
        sampler = nullptr;
        if (!sampling) {
            sampler = llama_sampler_init_greedy();
        } else {
            sampler = llama_sampler_chain_init(llama_sampler_chain_default_params());
            if (sampling == 2) llama_sampler_chain_add(sampler, llama_sampler_init_penalties(
                llama_vocab_n_tokens(vocab), capacity, 1.0f, 0.0f, 1.5f));
            llama_sampler_chain_add(sampler, llama_sampler_init_top_k(20));
            llama_sampler_chain_add(sampler, llama_sampler_init_top_p(0.95f, 1));
            llama_sampler_chain_add(sampler, llama_sampler_init_temp(sampling == 1 ? 0.6f : 1.0f));
            // A restarted sampling session has a new deterministic stream.
            llama_sampler_chain_add(sampler, llama_sampler_init_dist(1729u + count));
        }
        require(sampler, "采样器初始化失败。");
    }

    void start(const char *prompt, int maxOut, int sampling, bool reuse, const int32_t *resume, int count) {
        checkMemory();
        auto ids = tokenize(prompt);
        require(count >= 0 && count <= capacity && (!count || resume), "无效的恢复记录。");
        require(sampling >= 0 && sampling <= 2, "无效的采样模式。");
        maxOutput = maxOut > 0 ? maxOut : capacity - int(ids.size());
        require(maxOutput > 0 && maxOutput <= capacity - int(ids.size()) && maxOutput >= count &&
                (!sampling || maxOutput > 136), "剩余上下文不足，请缩短题目或关闭知识补充。");
        int cached = 0;
        if (reuse) {
            const int bound = std::min(m.processed, int(ids.size()) - 1);
            while (cached < bound && tokens[cached] == ids[cached]) ++cached;
        }
        auto memory = llama_get_memory(ctx);
        if (!cached || !llama_memory_seq_rm(memory, 0, cached, -1) ||
                llama_memory_seq_pos_max(memory, 0) != cached - 1) {
            llama_memory_clear(memory, true);
            cached = 0;
        }
        const int threads = m.threads;
        m = {};
        m.threads = threads;
        m.available_min = std::min(loadMin, awai_available());
        loadMin = UINT64_MAX;
        m.processed = m.cached = cached;
        m.input_count = int(ids.size());
        m.thinking = sampling != 0;
        answerStart = m.input_count;
        tokens = std::move(ids);
        answer.clear();
        configureSampler(sampling, count);
        for (int i = 0; i < count; ++i) {
            append(resume[i]);
            llama_sampler_accept(sampler, resume[i]);
        }
        llama_perf_context_reset(ctx);
    }

    int step(int threads, bool finish) {
        require(sampler && threads >= 1 && threads <= 2, "引擎未就绪。");
        require(room(), "内存余量过低，已暂停。");
        if (m.generated >= maxOutput) return 2;
        if (m.threads != threads) {
            llama_set_n_threads(ctx, threads, threads);
            m.threads = threads;
        }
        if (m.thinking && (finish || m.loop_detected || maxOutput - m.generated <= 136)) {
            const auto close = tokenize("</think>\n\n");
            require(int(close.size()) + 128 <= maxOutput - m.generated, "无法保留完整答案空间。");
            for (auto t : close) append(t);
            m.thinking = false;
            m.forced_end = true;
            answerStart = int(tokens.size());
        }
        const int total = int(tokens.size());
        const int end = std::min(m.processed + batchSize, total);
        require(end > m.processed && end <= capacity, "上下文位置无效。");
        llama_batch_ext_clear(batch);
        for (llama_pos p = m.processed; p < end; ++p) {
            const auto idx = llama_batch_ext_add_token(batch, 0, tokens[p]);
            require(idx >= 0 && llama_batch_ext_set_pos(batch, idx, &p) &&
                    llama_batch_ext_set_output_logits(batch, idx, p == total - 1), "构建微批次失败。");
        }
        require(llama_process(ctx, LLAMA_PROCESS_TYPE_DECODE, batch) == 0, "模型计算失败。");
        m.processed = end;
        require(room(), "微批次后内存余量过低，已暂停。");
        if (end != total) return 0;
        const auto token = llama_sampler_sample(sampler, ctx, -1);
        require(token != LLAMA_TOKEN_NULL, "采样失败。");
        if (llama_vocab_is_eog(vocab, token)) return 1;
        append(token);
        if (hasRepetitionLoop()) {
            m.loop_detected = true;
            if (!m.thinking) return 3;
        }
        return m.generated >= maxOutput ? 2 : 0;
    }
};

awai_engine *awai_open(const char *path, int32_t capacity, int32_t kv, int32_t threads) try {
    setError("");
    require(path && (capacity == 512 || capacity == 1024 || capacity == 2048) &&
            kv >= 0 && kv <= 2 && threads >= 1 && threads <= 2, "模型配置无效。");
    checkMemory();
    loadLog.clear();
    std::call_once(initialized, [] { llama_log_set(logger, nullptr); llama_backend_init(); });
    auto e = std::make_unique<awai_engine>();
    e->capacity = capacity;
    e->m.threads = threads;
    e->loadMin = awai_available();
    auto mp = llama_model_default_params();
    mp.load_mode = LLAMA_LOAD_MODE_MMAP;
    mp.n_gpu_layers = 0;
    mp.use_extra_bufts = false;
    mp.progress_callback_user_data = e.get();
    mp.progress_callback = [](float, void *data) {
        auto &low = static_cast<awai_engine *>(data)->loadMin;
        low = std::min(low, awai_available());
        return low >= 64 * MiB;
    };
    e->model = llama_model_load_from_file(path, mp);
    checkMemory();
    require(e->model, "GGUF 加载失败，请检查引擎日志。");
    e->vocab = llama_model_get_vocab(e->model);
    require(e->vocab, "模型没有可用的分词器。");
    auto cp = llama_context_default_params();
    cp.n_ctx = capacity;
    cp.n_batch = cp.n_ubatch = batchSize;
    cp.n_threads = cp.n_threads_batch = threads;
    cp.n_seq_max = cp.n_outputs_max = cp.n_outputs_max_per_seq = 1;
    cp.no_perf = false;
    cp.type_k = cp.type_v = kv == 2 ? GGML_TYPE_Q8_0 : GGML_TYPE_F16;
    cp.flash_attn_type = kv == 0 ? LLAMA_FLASH_ATTN_TYPE_DISABLED : LLAMA_FLASH_ATTN_TYPE_ENABLED;
    e->ctx = llama_init_from_model(e->model, cp);
    checkMemory();
    require(e->ctx && llama_n_ctx_seq(e->ctx) >= uint32_t(capacity), "模型上下文初始化失败。");
    e->batch = llama_batch_ext_init(e->ctx);
    require(e->batch, "微批次初始化失败。");
    e->loadMin = std::min(e->loadMin, awai_available());
    return e.release();
} catch (const std::exception &ex) { setError(ex.what()); return nullptr; }

void awai_close(awai_engine *e) { delete e; }
bool awai_has_lora(const awai_engine *e) { return e && e->adapter; }

bool awai_set_lora(awai_engine *e, int32_t fd, float scale) try {
    require(e, "引擎未加载。");
    e->detach();
    if (fd < 0) return true;
    require(std::isfinite(scale) && scale != 0.0f, "LoRA 比例无效。");
    // The descriptor was already hashed by the caller. Duplicating it avoids
    // reopening a potentially replaced path between verification and use.
#ifdef _WIN32
    const auto copy = _dup(fd);
    FILE *raw = copy >= 0 ? _fdopen(copy, "rb") : nullptr;
    if (!raw && copy >= 0) _close(copy);
#else
    const auto copy = dup(fd);
    FILE *raw = copy >= 0 ? fdopen(copy, "rb") : nullptr;
    if (!raw && copy >= 0) close(copy);
#endif
    std::unique_ptr<FILE, decltype(&std::fclose)> file(raw, &std::fclose);
    require(file && std::fseek(raw, 0, SEEK_END) == 0, "无法打开 LoRA 文件。");
    const auto bytes = std::ftell(raw);
    require(bytes >= 24 && uint64_t(bytes) <= 128 * MiB, "LoRA 文件大小无效。");
    require(awai_available() >= 72 * MiB + 2 * uint64_t(bytes), "加载 LoRA 的内存余量不足。");
    std::rewind(raw);
    {
        std::unique_ptr<gguf_context, decltype(&gguf_free)> metadata(
            gguf_init_from_file_ptr(raw, {true, nullptr}), &gguf_free);
        auto *info = metadata.get();
        require(info && gguf_get_n_tensors(info) >= 2, "适配器缺少 GGUF 张量。");
        auto isString = [info](const char *key, const char *expected) {
            const auto i = gguf_find_key(info, key);
            return i >= 0 && gguf_get_kv_type(info, i) == GGUF_TYPE_STRING &&
                   std::strcmp(gguf_get_val_str(info, i), expected) == 0;
        };
        char arch[128]{};
        require(llama_model_meta_val_str(e->model, "general.architecture", arch, sizeof arch) > 0 &&
                isString("general.type", "adapter") && isString("adapter.type", "lora") &&
                isString("general.architecture", arch), "适配器类型或架构不匹配。");
        const auto alpha = gguf_find_key(info, "adapter.lora.alpha");
        require(alpha < 0 || (gguf_get_kv_type(info, alpha) == GGUF_TYPE_FLOAT32 &&
                std::isfinite(gguf_get_val_f32(info, alpha))), "LoRA alpha 无效。");
        bool hasPair = false;
        for (int64_t i = 0; i < gguf_get_n_tensors(info); ++i) {
            const std::string name = gguf_get_tensor_name(info, i);
            if (name.size() > 7 && name.compare(name.size()-7, 7, ".lora_a") == 0) hasPair = true;
        }
        require(hasPair, "未找到 LoRA 权重对。");
    }
    std::rewind(raw);
    e->adapter = llama_adapter_lora_init_from_file_ptr(e->model, raw);
    require(e->adapter, "LoRA 载入失败。");
    require(!llama_adapter_get_alora_n_invocation_tokens(e->adapter), "不支持 aLoRA。");
    require(llama_set_adapters_lora(e->ctx, &e->adapter, 1, &scale) == 0, "LoRA 绑定失败。");
    checkMemory();
    return true;
} catch (const std::exception &ex) {
    setError(ex.what());
    if (e && e->adapter) {
        try { e->detach(); } catch (...) {}
    }
    return false;
}

bool awai_start(awai_engine *e, const char *prompt, int32_t maxOut, int32_t sampling,
                bool reuse, const int32_t *resume, int32_t count) try {
    require(e, "引擎未加载。");
    e->start(prompt, maxOut, sampling, reuse, resume, count);
    return true;
} catch (const std::exception &ex) { setError(ex.what()); return false; }

bool awai_tool_grammar(awai_engine *e, const char *subject) try {
    require(e && subject && e->sampler && !e->m.thinking && !e->m.generated, "工具请求无效。");
    // Each model can select one JSON-typed operation from its subject or decline.
    // Parameter values must still pass SharedCore validation after JSON parsing.
    const std::string mode(subject);
    const char *rules = nullptr;
    if (mode == "math") {
        rules = R"gbnf(root ::= "{\"tool\":\"none\"}" | "{\"tool\":\"calc\",\"input\":\"" expr "\"}" | "{\"tool\":\"deriv\",\"input\":\"" expr "\"}" | "{\"tool\":\"sys\",\"input\":\"" syseq ";" syseq (";" syseq)? "\"}" | "{\"tool\":\"seq\",\"kind\":\"" ("ap" | "gp") "\",\"a1\":" num ",\"step\":" num ",\"n\":" uint "}" | "{\"tool\":\"prob\",\"op\":\"" ("A" | "C") "\",\"n\":" uint ",\"k\":" uint "}" | "{\"tool\":\"ellipse\",\"a\":" num ",\"b\":" num "}"
expr ::= [0-9a-zA-Z.+*/=()^,-]+
syseq ::= [0-9xyz.+*=-]+
uint ::= "0" | [1-9] [0-9]*
num ::= "-"? ("0" | [1-9] [0-9]*) ("." [0-9]+)?
)gbnf";
    } else if (mode == "physics") {
        rules = R"gbnf(root ::= "{\"tool\":\"none\"}" | "{\"tool\":\"force\",\"m\":" num ",\"a\":" num "}" | "{\"tool\":\"ohm\",\"U\":" num ",\"R\":" num "}" | "{\"tool\":\"energy\",\"m\":" num ",\"v\":" num "}" | "{\"tool\":\"circuit\",\"mode\":\"" ("series" | "parallel") "\",\"R1\":" num ",\"R2\":" num ",\"U\":" num "}" | "{\"tool\":\"horizontal\",\"v0\":" num ",\"h\":" num ",\"g\":" num "}" | "{\"tool\":\"incline\",\"theta\":" num ",\"mu\":" num ",\"g\":" num "}" | "{\"tool\":\"closed\",\"E\":" num ",\"r\":" num ",\"R\":" num "}" | "{\"tool\":\"lorentz\",\"m\":" num ",\"v\":" num ",\"q\":" num ",\"B\":" num "}"
num ::= "-"? ("0" | [1-9] [0-9]*) ("." [0-9]+)? ("e" ("-" | "+")? [0-9]+)?
)gbnf";
    } else if (mode == "chemistry") {
        rules = R"gbnf(root ::= "{\"tool\":\"none\"}" | "{\"tool\":\"balance\",\"eq\":\"" side "=" side "\"}" | "{\"tool\":\"mass\",\"formula\":\"" formula "\"}" | "{\"tool\":\"moles\",\"m\":" num ",\"M\":" num "}" | "{\"tool\":\"dilute\",\"c1\":" num ",\"V1\":" num ",\"V2\":" num "}" | "{\"tool\":\"stp\",\"n\":" num "}"
side ::= species ("+" species)*
species ::= "e^-" | formula ("^" [1-9]? ("+" | "-"))?
formula ::= [A-Z] [A-Za-z0-9()]*
num ::= "-"? ("0" | [1-9] [0-9]*) ("." [0-9]+)?
)gbnf";
    } else if (mode == "biology") {
        rules = R"gbnf(root ::= "{\"tool\":\"none\"}" | "{\"tool\":\"cross\",\"p1\":\"" pair "\",\"p2\":\"" pair "\"}" | "{\"tool\":\"dihybrid\",\"p1\":\"" quad "\",\"p2\":\"" quad "\"}" | "{\"tool\":\"capture\",\"M\":" num ",\"n\":" num ",\"m\":" num "}" | "{\"tool\":\"transfer\",\"prev\":" num ",\"next\":" num "}"
pair ::= [A-Za-z] [A-Za-z]
quad ::= [A-Za-z] [A-Za-z] [A-Za-z] [A-Za-z]
num ::= "-"? ("0" | [1-9] [0-9]*) ("." [0-9]+)?
)gbnf";
    }
    require(rules, "该模式没有工具模板。");
    auto grammar = llama_sampler_init_grammar(e->vocab, rules, "root");
    require(grammar, "语法约束初始化失败。");
    auto chain = llama_sampler_chain_init(llama_sampler_chain_default_params());
    if (!chain) { llama_sampler_free(grammar); throw std::runtime_error("采样链初始化失败。"); }
    llama_sampler_chain_add(chain, grammar);
    llama_sampler_chain_add(chain, e->sampler);
    e->sampler = chain;
    return true;
} catch (const std::exception &ex) { setError(ex.what()); return false; }

int32_t awai_step(awai_engine *e, int32_t threads, bool finish) try {
    require(e, "引擎未加载。");
    return e->step(threads, finish);
} catch (const std::exception &ex) { setError(ex.what()); return -1; }

awai_metrics awai_stats(const awai_engine *e) {
    if (!e) return {};
    auto stats = e->m;
    const auto perf = llama_perf_context(e->ctx);
    stats.prefill_ms = perf.t_p_eval_ms;
    stats.eval_ms = perf.t_eval_ms;
    return stats;
}

const int32_t *awai_output(const awai_engine *e) {
    return e && e->m.generated ? e->tokens.data() + e->m.input_count : nullptr;
}
const char *awai_answer(const awai_engine *e) { return e ? e->answer.c_str() : ""; }

// No full-size byte array is allocated in this bridge. Gate the optional file path
// on two state copies plus scratch space and leave the token journal intact.
bool awai_save(awai_engine *e, const char *path) try {
    if (!e || !path || !e->m.processed || e->m.processed >= int(e->tokens.size()) || !e->room()) return false;
    const size_t size = llama_state_seq_get_size(e->ctx, 0);
    if (!size || size > 128 * MiB || awai_available() < 48 * MiB + 2 * size) return false;
    return llama_state_seq_save_file(e->ctx, path, 0, e->tokens.data(), e->m.processed) != 0 && e->room();
} catch (...) { return false; }

bool awai_restore(awai_engine *e, const char *path) try {
    if (!e || !path || !e->room()) return false;
    std::unique_ptr<FILE, decltype(&std::fclose)> f(std::fopen(path, "rb"), &std::fclose);
    if (!f || std::fseek(f.get(), 0, SEEK_END)) return false;
    const auto size = std::ftell(f.get());
    if (size <= 0 || uint64_t(size) > 128 * MiB || awai_available() < 48 * MiB + 2 * uint64_t(size)) return false;
    std::vector<llama_token> saved(e->capacity);
    size_t count = 0;
    if (llama_state_seq_load_file(e->ctx, path, 0, saved.data(), saved.size(), &count) &&
        count > 0 && count < e->tokens.size() && std::equal(saved.begin(), saved.begin() + count, e->tokens.begin()) &&
        llama_memory_seq_pos_max(llama_get_memory(e->ctx), 0) == int(count) - 1 && e->room()) {
        e->m.processed = int(count);
        return true;
    }
    llama_memory_clear(llama_get_memory(e->ctx), true);
    e->m.processed = e->m.cached = 0;
    return false;
} catch (...) { return false; }
