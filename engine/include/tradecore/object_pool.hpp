// Fixed-size object pool with an intrusive free list.
//
// Order nodes are created and destroyed at a very high rate. A pool gives
// O(1) allocate/release without touching the global allocator, keeps nodes
// close together in memory, and never invalidates pointers to live objects
// (chunks are never moved or freed while the pool lives).
#pragma once

#include <cstddef>
#include <memory>
#include <new>
#include <utility>
#include <vector>

namespace tradecore {

template <typename T, std::size_t ChunkSize = 4096>
class ObjectPool {
  union Slot {
    Slot* next;
    alignas(T) unsigned char storage[sizeof(T)];
  };

 public:
  ObjectPool() = default;
  ObjectPool(const ObjectPool&) = delete;
  ObjectPool& operator=(const ObjectPool&) = delete;
  ~ObjectPool() = default;  // owner must release live objects first (T is trivially destructible here)

  template <typename... Args>
  T* create(Args&&... args) {
    if (free_ == nullptr) grow();
    Slot* s = free_;
    free_ = s->next;
    ++live_;
    return ::new (static_cast<void*>(s->storage)) T{std::forward<Args>(args)...};
  }

  void destroy(T* p) noexcept {
    p->~T();
    auto* s = reinterpret_cast<Slot*>(p);
    s->next = free_;
    free_ = s;
    --live_;
  }

  [[nodiscard]] std::size_t live() const noexcept { return live_; }
  [[nodiscard]] std::size_t capacity() const noexcept { return chunks_.size() * ChunkSize; }

 private:
  void grow() {
    chunks_.push_back(std::make_unique<Slot[]>(ChunkSize));
    Slot* chunk = chunks_.back().get();
    for (std::size_t i = 0; i < ChunkSize; ++i) {
      chunk[i].next = (i + 1 < ChunkSize) ? &chunk[i + 1] : free_;
    }
    free_ = chunk;
  }

  std::vector<std::unique_ptr<Slot[]>> chunks_;
  Slot* free_{nullptr};
  std::size_t live_{0};
};

}  // namespace tradecore
