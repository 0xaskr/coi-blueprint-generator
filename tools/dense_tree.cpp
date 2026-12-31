// 树形与多端口网络的布局加速器。只读匿名格框、端口和边，候选须由 Python 独立校验。
#include <algorithm>
#include <array>
#include <cstdint>
#include <cstdio>
#include <cmath>
#include <cstdlib>
#include <numeric>
#include <random>
#include <tuple>
#include <vector>
#include <cstring>
#include "flow_search.hpp"
#include "trunk_search.hpp"
using namespace std;

namespace {
using Mask = uint64_t;
constexpr int SIDE = 64, MAX = SIDE-2, N = 32;
using Rows = array<Mask, SIDE>;
Mask bit(int i) { return Mask(1) << i; }
constexpr int dx[] = {0, 1, 0, -1}, dy[] = {-1, 0, 1, 0};
struct Port { int x, y, d; };
struct Pose { int w, h; vector<Port> ports; int turn = -1; };
struct Edge { int peer, here, there, direct; };
struct Placed { int id, v, x, y; };
struct Block {
    Rows solid{}, tips{};
    int w=0, h=0, wire=0;
    vector<Placed> placed; // 第一台始终是子树根
    int area() const { return w*h; }
};

vector<Pose> poses[N];
vector<Edge> tree[N];
mt19937 rng;
int keep, radius, mode;
unsigned long long tested;
double wire_weight;

Port tip(const Block &b, int slot) {
    auto p = b.placed.front();
    auto t = poses[p.id][p.v].ports[slot];
    return {p.x+t.x, p.y+t.y, t.d};
}

Block single(int key, int index) {
    auto &p = poses[key][index];
    Block b;
    b.w=p.w; b.h=p.h;
    b.placed.push_back({key,index,1,1});
    for (int i=1; i<=p.h; ++i) b.solid[i]=bit(p.w+1)-2;
    for (auto t:p.ports) b.tips[t.y+1] |= bit(t.x+1);
    return b;
}

Block rotate(const Block &b) {
    Block result;
    result.h=b.w; result.w=b.h; result.wire=b.wire;
    for (auto p:b.placed) {
        const auto &v=poses[p.id][p.v];
        if (v.turn<0) return {};
        result.placed.push_back({p.id,v.turn,b.h+2-p.y-v.h,p.x});
    }
    for (int y=0;y<=b.h+1;++y) {
        for (auto row=b.solid[y];row;row&=row-1)
            result.solid[__builtin_ctzll(row)] |= bit(b.h+1-y);
        for (auto row=b.tips[y];row;row&=row-1)
            result.tips[__builtin_ctzll(row)] |= bit(b.h+1-y);
    }
    return result;
}

// 从矩形外沿同时向内洪泛。到达一个外接口后不能借它通往下一个。
bool reachable(const Block &b) {
    Mask inner=bit(b.w+1)-2, sides=bit(0)|bit(b.w+1);
    Rows seen{}, free;
    seen[0]=seen[b.h+1]=inner;
    for(int y=1;y<=b.h;++y) {
        seen[y]=sides;
        free[y]=inner & ~(b.solid[y]|b.tips[y]);
    }
    bool changed;
    do {
        changed=false;
        for(int dir:{1,-1}) {
            for(int y=dir>0?1:b.h;y>0 && y<=b.h;y+=dir) {
                Mask a=seen[y], n=a | ((seen[y-1]|seen[y+1]|(a<<1)|(a>>1)) & free[y]);
                while(a!=n) {
                    changed=true; a=n;
                    n |= ((a<<1)|(a>>1)) & free[y];
                }
                seen[y]=n;
            }
        }
    } while(changed);
    for(int y=1;y<=b.h;++y) {
        Mask connected=seen[y-1]|seen[y+1]|(seen[y]<<1)|(seen[y]>>1);
        if (b.tips[y]&inner&~connected) return false;
    }
    return true;
}

// 最短路只处理此次拼接的那条边。其余路径随子树平移或旋转。
bool wire(Block &c, Port a, Port b) {
    int start=a.y*SIDE+a.x, goal=b.y*SIDE+b.x;
    if (start!=goal) {
        int prev[SIDE*SIDE], todo[SIDE*SIDE];
        Rows used;
        Mask border=~(bit(c.w+1)-2);
        used[0]=used[c.h+1]=~Mask(0);
        for(int y=1;y<=c.h;++y) used[y]=c.solid[y]|c.tips[y]|border;
        used[a.y]|=bit(a.x);
        int head=0, tail=1;
        todo[0]=start;
        bool reached=false;
        while(head<tail && !reached) {
            int p=todo[head++];
            for(int step:{1,-1,SIDE,-SIDE}) {
                int q=p+step;
                if (used[q/SIDE]&bit(q%SIDE)) continue;
                used[q/SIDE]|=bit(q%SIDE); prev[q]=p;
                if (q==goal) { reached=true; break; }
                todo[tail++]=q;
            }
        }
        if(!reached) return false;
        for(int p=goal;p!=start;p=prev[p]) {
            c.solid[p/SIDE]|=bit(p%SIDE);
            ++c.wire;
        }
    }
    c.solid[a.y]|=bit(a.x);
    ++c.wire;
    return true;
}

struct Entry {
    double rank;
    Block block;
    bool operator<(const Entry &other) const { return rank < other.rank; }
};

struct Beam {
    vector<Entry> list;
    int parent_slot;
    bool final;
    double limit=1e30;
    explicit Beam(int slot, bool last):parent_slot(slot), final(last) {}

    void prune() {
        stable_sort(list.begin(),list.end());
        vector<Entry> next;
        // 相同边界的占格也可能有不同的拼接能力。以形状、根口位置分桶保留多样性。
        array<int, SIDE*SIDE> counts{};
        vector<uint64_t> buckets;
        for(auto &it:list) {
            auto &b=it.block;
            int shape=b.w*SIDE+b.h;
            Port t=parent_slot<0 ? Port{} : tip(b,parent_slot);
            uint64_t sig=(uint64_t(shape)<<32) | (t.x*64+t.y);
            if(counts[shape] >= (final?12:8)) continue;
            if(count(buckets.begin(),buckets.end(),sig)>=(final?12:3)) continue;
            ++counts[shape]; buckets.push_back(sig);
            next.push_back(std::move(it));
            if((int)next.size()==keep) break;
        }
        list.swap(next);
        if((int)list.size()==keep) limit=list.back().rank;
    }

    void join(const Block &a, const Block &b, Port s, Port t, int x, int y, bool direct) {
        ++tested;
        int ax=max(0,-x), ay=max(0,-y), bx=ax+x, by=ay+y;
        int w=max(ax+a.w,bx+b.w), h=max(ay+a.h,by+b.h);
        if(w>MAX||h>MAX) return;
        Port u{s.x+ax,s.y+ay,s.d}, v{t.x+bx,t.y+by,t.d};
        if(!direct && (min(u.x,v.x)<1 || max(u.x,v.x)>w || min(u.y,v.y)<1 || max(u.y,v.y)>h)) return;
        int len=direct?0:abs(u.x-v.x)+abs(u.y-v.y)+1;
        double rank=w*h + (final?.001:wire_weight)*(a.wire+b.wire+len);
        if(rank>limit) return;
        for(int row=max(ay,by);row<=min(ay+a.h+1,by+b.h+1);++row) {
            Mask l=(a.solid[row-ay]|a.tips[row-ay])<<ax, r=(b.solid[row-by]|b.tips[row-by])<<bx;
            if (direct || (u.x==v.x && u.y==v.y)) {
                if (row==u.y) l&=~bit(u.x);
                if (row==v.y) r&=~bit(v.x);
            }
            if(l&r) return;
        }
        Block c;
        c.w=w; c.h=h; c.wire=a.wire+b.wire;
        for(int i=0;i<=a.h+1;++i) {
            c.solid[ay+i]=a.solid[i]<<ax; c.tips[ay+i]=a.tips[i]<<ax;
        }
        for(int i=0;i<=b.h+1;++i) {
            c.solid[by+i]|=b.solid[i]<<bx; c.tips[by+i]|=b.tips[i]<<bx;
        }
        c.tips[u.y]&=~bit(u.x); c.tips[v.y]&=~bit(v.x);
        if(!direct && ((c.solid[u.y]&bit(u.x)) || (c.solid[v.y]&bit(v.x)) || !wire(c,u,v))) return;
        if(!reachable(c)) return;
        c.placed.reserve(a.placed.size()+b.placed.size());
        for(auto m:a.placed) c.placed.push_back({m.id,m.v,m.x+ax,m.y+ay});
        for(auto m:b.placed) c.placed.push_back({m.id,m.v,m.x+bx,m.y+by});
        rank=w*h+(final?.001:wire_weight)*c.wire;
        if (!final) {
            auto exposed=parent_slot<0?0:w-tip(c,parent_slot).x+1;
            rank += (mode%3)*exposed + (rng()%1000)*.000025*w*h;
        }
        list.push_back({rank,std::move(c)});
        if(list.size()>=size_t(keep*4)) prune();
    }
};

vector<Block> solve(int key, int parent, int slot) {
    vector<Edge> next;
    for (auto e:tree[key]) if(e.peer!=parent) next.push_back(e);
    shuffle(next.begin(),next.end(),rng);
    vector<Block> states;
    for(int i=0;i<int(poses[key].size());++i) {
        const auto &p=poses[key][i];
        if(slot>=0 && p.ports[slot].d!=1) continue;
        if(slot<0 && !next.empty() && p.ports[next[0].here].d!=1) continue;
        states.push_back(single(key,i));
    }
    for(auto e:next) {
        auto child=solve(e.peer,key,e.there);
        vector<Block> options;
        for(auto &item:child) {
            Block b=item;
            for(int r=0;r<4 && !b.placed.empty();++r) {
                options.push_back(b);
                if(r<3) b=rotate(b);
            }
        }
        Beam beam(slot,parent<0 && next.back().peer==e.peer);
        for(const Block &a:states) {
            Port u=tip(a,e.here);
            for(const Block &b:options) {
                Port v=tip(b,e.there);
                int x=u.x-v.x,y=u.y-v.y;
                if(e.direct && (u.d+2)%4==v.d) beam.join(a,b,u,v,x-dx[u.d],y-dy[u.d],true);
                for(int i=-radius;i<=radius;++i) {
                    int d=radius-abs(i);
                    for(int j=-d;j<=d;++j) beam.join(a,b,u,v,x+i,y+j,false);
                }
            }
        }
        beam.prune(); states.clear();
        for(auto &entry:beam.list) states.push_back(std::move(entry.block));
        if(states.empty()) break;
    }
    return states;
}
// 先拆掉原路径，固定所有端点，再对整棵树做最短路修复。
// 退火时允许面积暂时上升，非法的端口和不可达的外接口始终拒绝。
using Layout = array<Placed,N>;
struct Line { Port a,b; int length; };
int count_nodes;
Mask used_slots[N];

bool insert(Block &b, Port p) {
    if ((b.tips[p.y]|b.solid[p.y]) & bit(p.x)) return false;
    b.tips[p.y]|=bit(p.x);
    return true;
}

bool rebuild(Block &b, Layout &layout, int max_area) {
    int l=SIDE,t=SIDE,r=-SIDE,h=-SIDE;
    for(int i=0;i<count_nodes;i++) {
        auto p=layout[i];
        auto &v=poses[i][p.v];
        l=min(l,p.x); t=min(t,p.y); r=max(r,p.x+v.w); h=max(h,p.y+v.h);
    }
    b.w=r-l; b.h=h-t;
    if(b.w>MAX || b.h>MAX || b.area()>max_area) return false;
    for(int i=0;i<count_nodes;i++) {
        auto &p=layout[i];
        auto &v=poses[i][p.v];
        p.x+=1-l; p.y+=1-t;
        Mask row=(bit(v.w)-1)<<p.x;
        for(int y=p.y;y<p.y+v.h;y++) {
            if(b.solid[y]&row) return false;
            b.solid[y]|=row;
        }
    }
    auto mouth=[&](int i,int slot) {
        auto p=layout[i];
        auto q=poses[i][p.v].ports[slot];
        return Port{p.x+q.x,p.y+q.y,q.d};
    };
    Line lines[N];
    int n=0;
    for(int i=0;i<count_nodes;i++) {
        auto &v=poses[i][layout[i].v];
        for(int j=0;j<int(v.ports.size());j++)
            if(!(used_slots[i]&bit(j)) && !insert(b,mouth(i,j))) return false;
        for(auto e:tree[i]) if(e.peer>i) {
            auto a=mouth(i,e.here), c=mouth(e.peer,e.there);
            if(e.direct && (a.d+2)%4==c.d && a.x==c.x+dx[a.d] && a.y==c.y+dy[a.d]) continue;
            if(min(a.x,c.x)<1 || max(a.x,c.x)>b.w || min(a.y,c.y)<1 || max(a.y,c.y)>b.h) return false;
            int d=abs(a.x-c.x)+abs(a.y-c.y);
            if(!insert(b,a) || (d && !insert(b,c))) return false;
            lines[n++]={a,c,d};
        }
    }
    sort(lines,lines+n,[](auto &a,auto &b){return a.length<b.length;});
    for(int i=0;i<n;i++) {
        auto [a,c,d]=lines[i];
        b.tips[a.y]&=~bit(a.x); b.tips[c.y]&=~bit(c.x);
        if(!wire(b,a,c)) return false;
    }
    return reachable(b);
}

Mask branch(int i, int parent) {
    Mask nodes=bit(i);
    for(auto e:tree[i]) if(e.peer!=parent) nodes|=branch(e.peer,i);
    return nodes;
}

// 既移动单台，也沿分割线推挤、平移整条支线和边缘对齐的机群。
vector<Block> refine(Layout initial, int steps) {
    vector<Mask> branches;
    for(int i=0;i<count_nodes;i++) for(auto e:tree[i])
        if(e.peer>i) branches.push_back(branch(i,e.peer));
    Block start;
    if(!rebuild(start,initial,MAX*MAX)) return {};
    Block best=start;
    best.placed.assign(initial.begin(),initial.begin()+count_nodes);
    Layout current=initial;
    double weight=.3+(mode%7)*.35;
    auto cost=[&](const Block &b){return b.area()+weight*b.wire;};
    double energy=cost(best);
    for(int step=0;step<steps;step++) {
        ++tested;
        double temp=.25+start.area()*.043*exp(-5.*(step%50000)/50000.);
        int i=rng()%count_nodes, dim=rng()%2, kind=rng()%12;
        Mask scope=bit(i);
        Layout trial=current;
        auto edge=[&](int j,bool far) {
            auto p=current[j];
            auto &v=poses[j][p.v];
            return dim ? p.y+far*v.h : p.x+far*v.w;
        };
        if(kind<2 && !branches.empty()) scope=branches[rng()%branches.size()];
        if(kind>=2 && kind<7) {
            bool far=rng()%2;
            int cut=edge(i,far);
            for(int j=0;j<count_nodes;j++)
                if(kind<5 ? edge(j,far)>=cut : edge(j,far)==cut) scope|=bit(j);
        }
        int dist=1+(rng()%5==0 ? rng()%4 : 0);
        if(rng()%2) dist=-dist;
        if(kind>=10) {
            auto &p=trial[i];
            int index=rng()%poses[i].size();
            if(rng()%2) {
                p.x+=poses[i][p.v].w-poses[i][index].w;
                p.y+=poses[i][p.v].h-poses[i][index].h;
            }
            p.v=index;
            if(kind==11) dist=0;
        }
        if(scope==bit(count_nodes)-1) continue;
        for(Mask s=scope;s;s&=s-1) {
            auto &p=trial[__builtin_ctzll(s)];
            (dim?p.y:p.x)+=dist;
        }
        Block b;
        if(!rebuild(b,trial,int(energy+6*temp))) continue;
        if(make_tuple(b.area(),b.wire)<make_tuple(best.area(),best.wire)) {
            best=b;
            best.placed.assign(trial.begin(),trial.begin()+count_nodes);
        }
        double delta=cost(b)-energy;
        if(delta<=0 || exp(-delta/temp)*rng.max()>rng()) {
            current=trial;
            energy=cost(b);
        }
    }
    return {std::move(best)};
}
} // namespace

int main(int argc, char **argv) {
    if(argc==2 && !strcmp(argv[1],"--trunks"))return trunks::Search{}.run();
    if(argc==2 && !strcmp(argv[1],"--network"))return flow::Search{}.run();
    int n,root,seed;
    if(scanf("%d%d%d%d%d",&n,&root,&keep,&radius,&seed)!=5||n<1||n>N||root< -1||root>=n||keep<=0||keep>2000000||radius<0||radius>MAX||seed<0) return 1;
    count_nodes=n;
    rng.seed(seed); mode=seed; wire_weight=.4+(seed%9)*.5;
    for(int i=0;i<n;++i) {
        int m;
        if(scanf("%d",&m)!=1 || m<=0 || m>2048) return 1;
        int size=m;
        while(m--) {
            Pose p; int count;
            if(scanf("%d%d%d%d",&p.w,&p.h,&p.turn,&count)!=4||min(p.w,p.h)<1||max(p.w,p.h)>MAX) return 1;
            if(count<0 || count>63 || p.turn< -1 || p.turn>=size || (!poses[i].empty() && int(poses[i][0].ports.size())!=count)) return 1;
            while(count--) {
                Port pt;
                if(scanf("%d%d%d",&pt.x,&pt.y,&pt.d)!=3) return 1;
                if(pt.x< -1||pt.x>p.w||pt.y< -1||pt.y>p.h||pt.d<0||pt.d>3) return 1;
                p.ports.push_back(pt);
            }
            poses[i].push_back(std::move(p));
        }
    }
    for(int i=1;i<n;++i) {
        int a,b,x,y,d;
        if(scanf("%d%d%d%d%d",&a,&b,&x,&y,&d)!=5) return 1;
        if(min(a,b)<0 || max(a,b)>=n || min(x,y)<0 || x>=int(poses[a][0].ports.size()) ||
           y>=int(poses[b][0].ports.size()) || (used_slots[a]&bit(x)) || (used_slots[b]&bit(y)) ||
           (branch(a,-1)&bit(b))) return 1;
        used_slots[a]|=bit(x); used_slots[b]|=bit(y);
        tree[a].push_back({b,x,y,d}); tree[b].push_back({a,y,x,d});
    }
    vector<Block> results;
    if(root>=0) {
        results=solve(root,-1,-1);
    } else {
        Layout initial{};
        Mask seen=0;
        for(int i=0;i<n;i++) {
            Placed p;
            if(scanf("%d%d%d%d",&p.id,&p.v,&p.x,&p.y)!=4 || p.id<0 || p.id>=n || p.v<0 ||
               p.v>=int(poses[p.id].size()) || min(p.x,p.y)<0 || max(p.x,p.y)>=MAX || (seen&bit(p.id))) return 1;
            initial[p.id]=p; seen|=bit(p.id);
        }
        results=refine(initial,keep);
    }
    printf("%llu\n",tested);
    for(auto &b:results) {
        printf("%d %d %d",b.w,b.h,b.wire);
        for(auto p:b.placed) printf(" %d %d %d %d",p.id,p.v,p.x-1,p.y-1);
        printf("\n");
    }
}
