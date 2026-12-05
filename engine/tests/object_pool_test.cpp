#include <gtest/gtest.h>

#include <set>
#include <vector>

#include "tradecore/object_pool.hpp"

using tradecore::ObjectPool;

namespace {
struct Pod {
  int a;
  long b;
};
}  // namespace

TEST(ObjectPoolTest, ReusesReleasedSlots) {
  ObjectPool<Pod, 8> pool;
  Pod* p = pool.create(Pod{1, 2});
  EXPECT_EQ(p->a, 1);
  pool.destroy(p);
  Pod* q = pool.create(Pod{3, 4});
  EXPECT_EQ(p, q);  // LIFO free list
  EXPECT_EQ(pool.live(), 1u);
  pool.destroy(q);
}

TEST(ObjectPoolTest, GrowsInChunksAndPointersStayValid) {
  ObjectPool<Pod, 4> pool;
  std::vector<Pod*> ptrs;
  for (int i = 0; i < 37; ++i) ptrs.push_back(pool.create(Pod{i, i * 10L}));
  EXPECT_EQ(pool.capacity(), 40u);
  std::set<Pod*> unique(ptrs.begin(), ptrs.end());
  EXPECT_EQ(unique.size(), 37u);
  for (int i = 0; i < 37; ++i) EXPECT_EQ(ptrs[static_cast<std::size_t>(i)]->b, i * 10L);
  for (auto* p : ptrs) pool.destroy(p);
  EXPECT_EQ(pool.live(), 0u);
}
