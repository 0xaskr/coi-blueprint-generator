// 多端口网络的布局与布线联合退火。只接受匿名几何和端口，输出仍须独立校验。
#pragma once
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <numeric>
#include <random>
#include <vector>

namespace flow {
using namespace std;
constexpr int dx[]={0,1,0,-1}, dy[]={-1,0,1,0};
constexpr int levels=6; // Z=0 至 Z=5，实际可用高度由每条边传入
struct Port { int x,y,d; };
struct Pose { int w,h; vector<Port> ports; };
struct Position { int x,y,v; };
struct Node { int outside; vector<Pose> variants; vector<int> edges; };
struct Edge { int a,b,i,j,direct,kind,max_z,radius; }; // kind: 0 平面，1 立管，2 升降机
struct Wire {
    // path 是主段。两端引线从设备向外记录，末两格依次为升降机的低口和高口。
    // occupied 按 z*area+y*w+x 计，支柱和升降机在 columns 中预留全部层。
    vector<int> path, occupied, columns, lead, tail;
    int height=0, faults=0, length=0;
};
struct Cell {
    int body=0, post=0, total=0, owner=0;
    int used[levels]={};
};
struct Score {
    int overlap=0, conflicts=0, length=0;
    double cost(double price) const { return length + price*(conflicts+3*overlap); }
    bool valid() const {return overlap==0 && conflicts==0;}
};
struct Entry {
    int rank,cost,cell;
    bool operator<(const Entry &b) const {
        return rank!=b.rank ? rank>b.rank : cost<b.cost;
    }
};

class Search {
    int w,h,area,n,m,penalty=10;
    mt19937 rng;
    vector<Cell> grid;
    vector<Node> nodes;
    vector<Edge> edges;
    vector<Position> pos, solution;
    vector<Wire> wires, answer;
    vector<int> seen, dist, prev, order;
    vector<Entry> heap;
    int stamp=0;
    bool rough=true;
    Score score, best{0,0,100000000};
    int random(int limit){ return rng()%limit; }
    const Pose& pose(int id) const {return nodes[id].variants[pos[id].v];}
    bool inside(int x,int y) const {return (unsigned)x<(unsigned)w && (unsigned)y<(unsigned)h;}
    int index(int x,int y) const {return y*w+x;}
    Port tip(int id,int slot) const {
        Port p=pose(id).ports[slot];
        return {pos[id].x+p.x+dx[p.d],pos[id].y+p.y+dy[p.d],p.d};
    }
    void body(int id,int delta) {
        auto &v=pose(id); auto &p=pos[id];
        for(int y=p.y;y<p.y+v.h;++y) for(int x=p.x;x<p.x+v.w;++x){
            auto &c=grid[index(x,y)];
            score.overlap+=delta*(c.body-(delta<0));
            score.conflicts+=delta*(c.total+c.post);
            c.body+=delta;c.owner+=delta*id;
        }
    }
    void track(const Wire &wire,int delta){
        score.conflicts+=delta*wire.faults;
        score.length+=delta*wire.length;
        for(int v:wire.occupied){
            auto &c=grid[v%area]; int &count=c.used[v/area];
            score.conflicts += delta*(count-(delta<0)+c.body+c.post);
            c.total+=delta; count+=delta;
        }
        for(int v:wire.columns){
            auto &c=grid[v];
            score.conflicts += delta*(c.total+c.body+c.post-(delta<0));
            c.post+=delta;
        }
    }
    int routeCost(int point,int z) const {
        const auto &c=grid[point];
        return 1 + penalty*(c.used[z]+c.body+c.post);
    }
    // 允许暂时冲突，让路径在拥堵时能逐步协商出通道。每次仅拆除受移动影响的边。
    int route(int start,int end,int z,int limit,vector<int> &path){
        ++stamp;
        heap.clear();
        int ex=end%w, ey=end/w;
        int init=routeCost(start,z);
        // 终点的占用代价与接近方向无关，提前计入以免在拥堵的端点遍历全图。
        if(start!=end) init+=routeCost(end,z)-1;
        heap.push_back({init,init,start});
        seen[start]=stamp; dist[start]=init; prev[start]=-1;
        while(!heap.empty()){
            pop_heap(heap.begin(),heap.end());
            Entry head=heap.back();heap.pop_back();
            if(head.rank>=limit) break;
            int a=head.cell,x=a%w,y=a/w;
            if(head.cost!=dist[a]) continue;
            if(a==end){
                for(int u=a;u>=0;u=prev[u]) path.push_back(u);
                reverse(path.begin(),path.end());
                return head.cost;
            }
            for(int d=0;d<4;++d){
                int nx=x+dx[d],ny=y+dy[d];
                if(!inside(nx,ny)) continue;
                int b=index(nx,ny);
                int cost=head.cost+(b==end?1:routeCost(b,z));
                int rank=cost+abs(nx-ex)+abs(ny-ey);
                if(rank>=limit || (seen[b]==stamp&&dist[b]<=cost)) continue;
                seen[b]=stamp; dist[b]=cost; prev[b]=a;
                heap.push_back({rank,cost,b});push_heap(heap.begin(),heap.end());
            }
        }
        return limit;
    }
    // 中间立柱占用一整列。两侧各覆盖 radius 个支承点。
    bool support(Wire &line, const Edge &e) {
        int size=(int)line.path.size(),r=e.radius;
        int first=e.kind==1 ? r+1 : 0;
        int stop=e.kind==1 ? size-1-r : size;
        while(first<stop){
            int i=min(size-1, first+r);
            for(;i>=max(0,first-r);--i){
                auto &c=grid[line.path[i]];
                if(!c.body&&!c.post&&!c.total) break;
            }
            if(i<max(0,first-r))return false;
            line.columns.push_back(line.path[i]);
            first=i+r+1;
        }
        return true;
    }
    struct Stub { int entry; vector<int> ground; int low,high; };
    vector<Stub> landings(Port p, bool direct, const vector<int>& route, bool reverse){
        vector<Stub> options;
        vector<int> ground;
        auto ahead=[&](int i){return route[reverse?route.size()-1-i:i];};
        for(int i=0;i<int(route.size()) && i<6;++i){
            int u=ahead(i);
            auto clear=[&](int v){
                auto &c=grid[v];return !c.total&&!c.post&&!c.body;
            };
            if(!clear(u)) break;
            auto x=u%w,y=u/w;
            // 可沿前几格地面带转向，也可直接在设备正面装升降机（q=4）。
            for(int q=0;q<5;++q){
                if(q==4 && (i||!direct))continue;
                int d=q==4?p.d:q;
                if(i>1 && (i+1>=int(route.size())||index(x+dx[d],y+dy[d])!=ahead(i+1)))continue;
                int count=q==4?2:3;
                if(!inside(x+count*dx[d],y+count*dy[d]))continue;
                int step=dx[d]+w*dy[d];
                int low=u+step*(count-2),high=u+step*(count-1);
                if(!clear(low)||!clear(high)||find(ground.begin(),ground.end(),low)!=ground.end()
                   ||find(ground.begin(),ground.end(),high)!=ground.end())continue;
                options.push_back({high+step,ground,low,high});
                if(count==3)options.back().ground.push_back(u);
            }
            ground.push_back(u);
        }
        return options;
    }
    void bridge(const Edge &e, Port a, Port b, Wire &flat,int cost){
        auto left=landings(a,e.direct,flat.path,false);
        if(left.empty())return;
        auto right=landings(b,e.direct,flat.path,true);
        if(right.empty())return;
        int original=cost;
        for(auto &start:left)for(auto &end:right){
            int s=start.entry,t=end.entry;
            int extra=6+start.ground.size()+end.ground.size();
            int low=extra+abs(s%w-t%w)+abs(s/w-t/w);
            if(low>=cost||grid[s].body||grid[t].body)continue;
            bool clash=false;
            for(auto *side:{&start,&end}){
                for(int c:side->ground)if(grid[c].body++)clash=true;
                if(grid[side->low].body++)clash=true;
                if(grid[side->high].body++)clash=true;
            }
            for(int z=1;!clash && z<=e.max_z && low+z<cost;++z){
                if(grid[s].body||grid[t].body||grid[s].used[z]||grid[t].used[z])continue;
                Wire raised;
                int price=route(s,t,z,cost-extra-z,raised.path);
                if(price+extra+z>=cost || raised.path.empty())continue;
                if(any_of(raised.path.begin(),raised.path.end(),[&](int i){return grid[i].body;}))continue;
                if(!support(raised,e))continue;
                raised.height=z;
                raised.length=raised.path.size()+extra+z;
                raised.columns.insert(raised.columns.end(),{start.low,start.high,end.low,end.high});
                raised.lead=start.ground;
                raised.tail=end.ground;
                for(auto *side:{&start,&end})for(int c:side->ground)raised.occupied.push_back(c);
                raised.lead.insert(raised.lead.end(),{start.low,start.high});
                raised.tail.insert(raised.tail.end(),{end.low,end.high});
                for(int c:raised.path) if(find(raised.columns.begin(),raised.columns.end(),c)==raised.columns.end())
                    raised.occupied.push_back(c+z*area);
                flat=std::move(raised); cost=price+extra+z;
                break;
            }
            for(auto *side:{&start,&end}){
                for(int c:side->ground)--grid[c].body;
                --grid[side->low].body;--grid[side->high].body;
            }
            if(cost<original && cost<=flat.length)return;
        }
    }
    Wire connect(const Edge &e){
        Wire flat;
        Port a=tip(e.a,e.i),b=tip(e.b,e.j);
        if(e.direct && (a.d+2)%4==b.d && a.x==b.x-dx[b.d] && a.y==b.y-dy[b.d]) return flat;
        flat.length=abs(a.x-b.x)+abs(a.y-b.y)+1;
        if(!inside(a.x,a.y)||!inside(b.x,b.y)){
            flat.faults=8;
            return flat;
        }
        int u=index(a.x,a.y),v=index(b.x,b.y);
        if(rough) {
            flat.occupied.push_back(u);
            if(u!=v) flat.occupied.push_back(v);
            flat.length+=2*((b.x-a.x)*dx[a.d]+(b.y-a.y)*dy[a.d]<0);
            flat.length+=2*((a.x-b.x)*dx[b.d]+(a.y-b.y)*dy[b.d]<0);
            if(!e.kind || (nodes[e.b].edges.size()==1 && pose(e.b).w==1))flat.length*=4;
            return flat;
        }
        int cost=route(u,v,0,100000000,flat.path);
        flat.occupied=flat.path;
        int lower=flat.length;
        flat.length=flat.path.size();
        if(!e.kind || cost<=lower+2 || grid[u].body || grid[v].body) return flat;
        if(e.kind==2){
            if(cost>=lower+penalty)bridge(e,a,b,flat,cost);
            return flat;
        }
        for(int z=1;z<=e.max_z;++z){
            int extra=2*z+1;
            if(grid[u].used[z-1]||grid[v].used[z-1]||grid[u].post||grid[v].post)break;
            if(cost<=extra+lower)break;
            Wire raised;
            int price=route(u,v,z,cost-extra,raised.path);
            if(price+extra>=cost||raised.path.empty())continue;
            if(!support(raised,e))continue;
            raised.height=z;
            raised.length=raised.path.size()+extra;
            for(int level=0;level<z;++level) {
                raised.occupied.push_back(u+level*area);
                raised.occupied.push_back(v+level*area);
            }
            for(int c:raised.path) if(find(raised.columns.begin(),raised.columns.end(),c)==raised.columns.end())
                raised.occupied.push_back(c+z*area);
            flat=std::move(raised); cost=price+extra;
        }
        return flat;
    }
    void reset(){
        fill(grid.begin(),grid.end(),Cell{});
        score={};
        for(int i=0;i<n;++i)body(i,1);
        shuffle(order.begin(),order.end(),rng);
        for(int i:order){wires[i]=connect(edges[i]);track(wires[i],1);}
    }
    void clampToBox(int id,Position &p){
        const auto &v=nodes[id].variants[p.v];
        p.x=clamp(p.x,0,w-v.w);p.y=clamp(p.y,0,h-v.h);
        if(nodes[id].outside){
            int d=v.ports[0].d;
            if(d==0)p.y=0;
            if(d==1)p.x=w-v.w;
            if(d==2)p.y=h-v.h;
            if(d==3)p.x=0;
        }
    }
    Position proposal(int id){
        Position p=pos[id];
        int kind=random(100);
        auto &node=nodes[id];
        if(kind<35||kind>=76)p.v=random(node.variants.size());
        auto &v=node.variants[p.v];
        if(v.w>w||v.h>h)return pos[id];
        if(kind<18)return clampToBox(id,p),p;
        if(kind<76){
            int step=random(5)?1:1+random(5);
            int d=random(4);
            p.x+=step*dx[d];p.y+=step*dy[d];
        }else if(kind<96&&!node.edges.empty()){
            const auto &e=edges[node.edges[random(node.edges.size())]];
            bool src=e.a==id;
            auto peer=src?tip(e.b,e.j):tip(e.a,e.i);
            auto self=v.ports[src?e.i:e.j];
            int gap=random(4)==0?random(5)+1:random(2);
            p.x=peer.x-self.x-gap*dx[self.d];
            p.y=peer.y-self.y-gap*dy[self.d];
        }else{
            p.x=random(w-v.w+1);p.y=random(h-v.h+1);
        }
        clampToBox(id,p);
        return p;
    }
    void save(){
        if(score.valid() && score.length<best.length){
            best=score; solution=pos; answer=wires;
        }
    }
    void conflicts(vector<int>& focus){
        focus.clear();
        for(int i=0;i<m;++i){
            auto &wire=wires[i];
            bool bad=wire.faults;
            for(int v:wire.occupied){
                auto &c=grid[v%area];
                if(c.body==1) focus.push_back(c.owner);
                if(c.used[v/area]>1||c.body||c.post)bad=true;
            }
            for(int v:wire.columns){
                auto &c=grid[v];
                if(c.body==1) focus.push_back(c.owner);
                if(c.total||c.body||c.post>1)bad=true;
            }
            if(bad){focus.push_back(edges[i].a);focus.push_back(edges[i].b);}
        }
    }
    void anneal(int steps){
        reset();
        if(!rough)save();
        vector<Wire> backup;
        vector<int> changed,focus;
        vector<Position> record;
        Score least{10000,0,0};
        for(int iteration=0;iteration<steps;++iteration){
            double time=double(iteration)/steps;
            // 先用端口间距找布局，精排后半程反复回温，按冲突点选择扰动目标。
            double phase=rough||time<0.5?time:0.5+fmod(time,0.125)*4;
            double temp=rough?18*exp(-3.4*time):12*exp(-2.7*phase);
            double price=rough ? 3+19*time : 4+43*phase*phase;
            penalty=max(4,int(price*1.5));
            if(!rough && (iteration%40==0)){
                if(score.cost(1000)<least.cost(1000)){least=score;record=pos;}
                if(iteration%2000==0 && time>0.5){
                    if(time>0.6 && score.cost(1000)>least.cost(1000))pos=record;
                    reset();
                }
                conflicts(focus);
                save();
            }
            int id=focus.empty()||random(100)<35?random(n):focus[random(focus.size())];
            auto old=pos[id],p=proposal(id);
            if(p.x==old.x&&p.y==old.y&&p.v==old.v)continue;
            Score before=score;
            backup.clear();
            // 除相连边外，部分移动同步拆除被新占地阻断的过路线。
            changed=nodes[id].edges;
            body(id,-1);pos[id]=p;body(id,1);
            bool accept=false;
            if(score.overlap<=max(before.overlap,rough?20:1)){
                if(!rough && random(2)){
                    for(int i=0;i<m;++i){
                        if(edges[i].a==id||edges[i].b==id)continue;
                        auto &line=wires[i];
                        bool hit=false;
                        for(int a:line.occupied)if(grid[a%area].body && grid[a%area].owner==id){hit=true;break;}
                        if(!hit)for(int a:line.columns)if(grid[a].body){hit=true;break;}
                        if(hit)changed.push_back(i);
                    }
                    shuffle(changed.begin(),changed.end(),rng);
                }
                for(int i:changed){
                    track(wires[i],-1);
                    backup.push_back(std::move(wires[i]));
                }
                for(int i:changed){wires[i]=connect(edges[i]);track(wires[i],1);}
                double diff=score.cost(price)-before.cost(price);
                accept=diff<=0||generate_canonical<double,32>(rng)<exp(-diff/temp);
                if(!accept){
                    int j=0;
                    for(int i:changed){
                        track(wires[i],-1);
                        wires[i]=std::move(backup[j++]);track(wires[i],1);
                    }
                }
            }
            if(!accept){
                body(id,-1);pos[id]=old;body(id,1);
            }else if(!rough)save();
        }
    }
public:
    int run(){
        int seed,steps;
        if(scanf("%d%d%d%d%d%d",&n,&m,&w,&h,&seed,&steps)!=6 || n<1||n>1000||m<=0||m>6000||w<1||h<1||w>1024||h>1024||steps<1||steps>5000000)return 1;
        rng.seed(seed);
        area=w*h;
        grid.resize(area);seen.resize(area);dist.resize(area);prev.resize(area);
        pos.resize(n);nodes.resize(n);wires.resize(m);edges.resize(m);
        order.resize(m);iota(order.begin(),order.end(),0);
        for(int i=0;i<n;++i){
            auto &node=nodes[i]; int variants;
            if(scanf("%d%d",&node.outside,&variants)!=2||node.outside<0||variants<=0||variants>4096)return 1;
            node.variants.resize(variants);
            int first=-1;
            for(int j=0;j<variants;++j){
                auto &v=node.variants[j]; int count;
                if(scanf("%d%d%d",&v.w,&v.h,&count)!=3||v.w<1||v.h<1||v.w>1024||v.h>1024||count<0||count>64)return 1;
                if(v.w<=w&&v.h<=h)first=j;
                v.ports.resize(count);
                for(auto &p:v.ports)if(scanf("%d%d%d",&p.x,&p.y,&p.d)!=3||p.x<0||p.x>=v.w||p.y<0||p.y>=v.h||p.d<0||p.d>3)return 1;
                if((j&&count!=int(node.variants[0].ports.size())) || node.outside>count)return 1;
            }
            if(first<0)return 1;
            pos[i]={random(w),random(h),first};
            clampToBox(i,pos[i]);
        }
        for(int i=0;i<m;++i){
            auto &e=edges[i];
            if(scanf("%d%d%d%d%d%d%d%d",&e.a,&e.b,&e.i,&e.j,&e.direct,&e.kind,&e.max_z,&e.radius)!=8
                ||e.a<0||e.b<0||e.a>=n||e.b>=n||e.a==e.b||e.i<0||e.j<0
                ||e.i>=int(nodes[e.a].variants[0].ports.size())||e.j>=int(nodes[e.b].variants[0].ports.size())
                ||e.direct<0||e.direct>1||e.kind<0||e.kind>2||e.max_z<0||e.max_z>=levels||e.radius<0||e.radius>1024)return 1;
            nodes[e.a].edges.push_back(i);nodes[e.b].edges.push_back(i);
        }
        // 可选的上一轮坐标用于缩框。外接口在新边界上重新投影。
        int warm;
        if(scanf("%d",&warm)==1 && warm){
            for(int i=0;i<n;++i){
                auto &p=pos[i];
                if(scanf("%d%d%d",&p.x,&p.y,&p.v)!=3 || p.v<0 || p.v>=int(nodes[i].variants.size())
                   || pose(i).w>w || pose(i).h>h)return 1;
                clampToBox(i,p);
            }
        }else anneal(steps);
        rough=false;
        anneal(steps);
        save();
        auto result=solution.empty()?score:best;
        printf("%d %d %d %d\n",int(!solution.empty()),result.overlap,result.conflicts,result.length);
        if(solution.empty())return 0;
        for(auto p:solution)printf("%d %d %d\n",p.x,p.y,p.v);
        for(auto &a:answer){
            printf("%d %d %d",a.height,(int)a.lead.size(),(int)a.tail.size());
            for(int c:a.lead)printf(" %d",c);
            for(int c:a.tail)printf(" %d",c);
            for(int c:a.path)printf(" %d",c);
            puts("");
        }
        return 0;
    }
};
}
