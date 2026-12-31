// 多端口网络。只接收匿名的设备几何和同料端口组。布线过程中才确定分合流拓扑。
#pragma once
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <numeric>
#include <random>
#include <vector>
#include <array>

namespace trunks {
using namespace std;
constexpr int dx[]={0,1,0,-1}, dy[]={-1,0,1,0};
constexpr int layers=6, INF=100000000;
struct Pin {int x,y,d;};
struct Port {int id,slot;};
struct Pose {int w,h;vector<int> heights;vector<Pin> pins, spare;};
struct Place {int x,y,v;};
struct Part {
    int outside; vector<Pose> poses;
    vector<int> nets, followers;
};
struct Net {
    int kind,level,shape;
    vector<Port> ends;
    vector<Pin> tips;
    vector<vector<int>> paths;
    vector<int> cells;
    bool direct=false;
};
struct Entry {
    int rank, cost, cell;
    bool operator<(const Entry& b) const {return rank!=b.rank ? rank>b.rank : cost<b.cost;}
};
struct Tile {
    int body=0, mouths=0, room=0;
};
struct Measure {
    int overlap=0, blocked=0, clearance=0, length=0;
    double cost(double hard, double space) const {
        return length + hard*(3*overlap + blocked) + space*clearance;
    }
};
struct Track {
    int use=0, history=0, tag=0, best=0, prev=0;
    int degree=0;
    bool vertical=false, nearZip=false;
};

class Search {
    int w,h,area,n,m;
    mt19937 rng;
    vector<Part> parts;
    vector<Net> nets;
    vector<Place> pos;
    vector<int> active, order, mobile;
    vector<Tile> grid;
    vector<int> reserved, spare, locks;
    vector<Track> tracks;
    vector<Entry> heap;
    Measure score;
    int stamp=0, price=0, flight=0;
    bool strict=false, support=false;
    vector<int> ceiling;
    int pick(int count){return rng()%count;}
    int at(int x,int y) const {return x+w*y;}
    int dist(int a,int b) const {return abs(a%w-b%w)+abs(a%area/w-b%area/w);}
    bool inside(int x,int y) const {return (unsigned)x<(unsigned)w && (unsigned)y<(unsigned)h;}
    const Pose& pose(int i) const {return parts[i].poses[pos[i].v];}
    Pin tip(Port port) const {
        auto a=pose(port.id).pins[port.slot];
        a.x+=pos[port.id].x+dx[a.d];a.y+=pos[port.id].y+dy[a.d];return a;
    }
    void clampBox(int i, Place& p) const {
        auto &a=parts[i].poses[p.v];
        p.x=clamp(p.x,0,w-a.w);p.y=clamp(p.y,0,h-a.h);
        if(parts[i].outside){
            int d=a.pins[0].d;
            if(d==0)p.y=0;
            if(d==1)p.x=w-a.w;
            if(d==2)p.y=h-a.h;
            if(d==3)p.x=0;
        }
    }
    // 单格末端随生产口一起移动。其面积、碰撞和朝向仍独立计算。
    void follow(int i){
        for(int j:parts[i].followers){
            auto &e=nets[j];
            Pin p=tip(e.ends[0]);
            int dst=e.ends[1].id;
            int k=0;
            for(auto& v:parts[dst].poses){
                if(v.pins[0].d==(p.d+2)%4)break;
                k++;
            }
            pos[dst]={p.x,p.y,k};
        }
    }
    void body(int i,int delta){
        auto p=pos[i];auto &v=pose(i);
        if(!inside(p.x,p.y)){
            score.blocked+=delta*5;return;
        }
        for(int y=p.y;y<p.y+v.h;y++)for(int x=p.x;x<p.x+v.w;x++){
            Tile &t=grid[at(x,y)];
            score.overlap+=delta*(t.body-(delta<0));
            score.blocked+=delta*t.mouths;
            score.clearance+=delta*t.room;
            t.body+=delta;
        }
        for(int j:parts[i].followers)body(nets[j].ends[1].id,delta);
    }
    static bool touching(Pin a,Pin b){
        return a.d==(b.d+2)%4 && a.x==b.x+dx[a.d] && a.y==b.y+dy[a.d];
    }
    void wire(int j,int delta){
        Net &e=nets[j];
        if(delta>0){
            for(int k=0;k<int(e.ends.size());k++)e.tips[k]=tip(e.ends[k]);
            e.direct=e.tips.size()==2 && touching(e.tips[0],e.tips[1]);
        }
        if(e.direct)return;
        int x0=w,x1=0,y0=h,y1=0;
        for(auto p:e.tips){
            if(!inside(p.x,p.y)){
                score.blocked+=delta*4;continue;
            }
            x0=min(x0,p.x);x1=max(x1,p.x);y0=min(y0,p.y);y1=max(y1,p.y);
            auto &t=grid[at(p.x,p.y)];
            int duplicate=0;
            for(auto a:e.tips)if(a.x==p.x&&a.y==p.y&&a.d<p.d)duplicate++;
            score.blocked+=delta*(t.body+t.mouths-(delta<0)-duplicate);
            t.mouths+=delta;
            // 货带和管道的起升净空。密排时允许与相邻设备共用这段空地。
            int depth=e.kind==2?2:e.kind==1?1:0;
            for(int r=1;r<=depth;r++){
                int x=p.x+r*dx[p.d],y=p.y+r*dy[p.d];
                if(inside(x,y)){
                    auto &u=grid[at(x,y)];
                    score.clearance+=delta*u.body;u.room+=delta;
                }else score.clearance+=delta;
            }
        }
        int length=max(0,x1-x0)+max(0,y1-y0)+1;
        for(auto p:e.tips){
            int behind=p.d%2 ? (x0+x1-2*p.x)*dx[p.d] : (y0+y1-2*p.y)*dy[p.d];
            if(behind<0)length+=3;
        }
        score.length+=delta*length*(e.kind==0?8:e.kind==2?3:1);
    }
    void prepare(){
        fill(grid.begin(),grid.end(),Tile{});score={};
        for(int i:active){follow(i);body(i,1);}
        for(int j=0;j<m;j++)wire(j,1);
    }
    Place proposal(int i){
        Place p=pos[i];
        auto &part=parts[i];int mode=pick(100);
        if(mode<25||mode>=72)p.v=pick(part.poses.size());
        auto &v=part.poses[p.v];
        if(v.w>w||v.h>h)return pos[i];
        if(mode<25){
            p.x+=(pose(i).w-v.w)/2;p.y+=(pose(i).h-v.h)/2;
        }else if(mode<72){
            int step=pick(4)?1:2+pick(6),d=pick(4);
            p.x+=step*dx[d];p.y+=step*dy[d];
        }else if(mode<93&&!part.nets.empty()){
            Net &e=nets[part.nets[pick(part.nets.size())]];
            auto peer=e.tips[pick(e.tips.size())];
            auto local=find_if(e.ends.begin(),e.ends.end(),[i](Port p){return p.id==i;});
            auto own=v.pins[local->slot];
            int gap=pick(2)?pick(5):0;
            p.x=peer.x-own.x-gap*dx[own.d];p.y=peer.y-own.y-gap*dy[own.d];
        }else{
            p.x=pick(w-v.w+1);p.y=pick(h-v.h+1);
        }
        clampBox(i,p);return p;
    }
    void move(int i,Place p,int other=-1,Place q={}){
        for(int j:parts[i].nets)wire(j,-1);
        if(other>=0)for(int j:parts[other].nets)
            if(find(parts[i].nets.begin(),parts[i].nets.end(),j)==parts[i].nets.end())wire(j,-1);
        auto change=[&](int k, Place a){body(k,-1);pos[k]=a;follow(k);body(k,1);};
        change(i,p);if(other>=0)change(other,q);
        for(int j:parts[i].nets)wire(j,1);
        if(other>=0)for(int j:parts[other].nets)
            if(find(parts[i].nets.begin(),parts[i].nets.end(),j)==parts[i].nets.end())wire(j,1);
    }
    void pack(int steps,bool warm){
        prepare();
        if(mobile.empty())return;
        double gap=1.0+pick(6)*2.0;
        vector<Place> record=pos;
        double best=score.cost(1e5,gap);
        for(int k=0;k<steps;k++){
            double time=double(k)/steps;
            double hard=1.5+200.0*time*time*time, space=gap*(0.2+time);
            double temp=(warm?14:64)*exp(-4.5*time);
            if(warm)hard+=20;
            int i=mobile[pick(mobile.size())], other=-1;
            auto old=pos[i],p=proposal(i);
            Place save{},q{};
            if(pick(100)<14){
                other=mobile[pick(mobile.size())];
                if(other==i||parts[i].outside!=parts[other].outside)continue;
                save=pos[other];p=old;q=save;
                swap(p.x,q.x);swap(p.y,q.y);
                if(pose(i).w==pose(other).w && pose(i).h==pose(other).h &&
                   parts[i].poses.size()==parts[other].poses.size() && pick(2)){
                    p.v=save.v;q.v=old.v;
                    if(parts[i].poses[p.v].w>w||parts[i].poses[p.v].h>h||
                       parts[other].poses[q.v].w>w||parts[other].poses[q.v].h>h)continue;
                }
                clampBox(i,p);clampBox(other,q);
            }
            if(p.x==old.x&&p.y==old.y&&p.v==old.v)continue;
            auto before=score;
            move(i,p,other,q);
            double diff=score.cost(hard,space)-before.cost(hard,space);
            if(diff>0 && generate_canonical<double,32>(rng)>=exp(-diff/temp)){
                move(i,old,other,save);
            }else if(score.cost(1e5,gap)<best){
                best=score.cost(1e5,gap);record=pos;
            }
        }
        if(!record.empty())pos=record;
        prepare();
    }
    // 网格顶点是一个运输格。负数是端口。相邻三格的跳跃表示用中间两格作升降机。
    // 分叉只能发生在水平段上，且两个 Any 口之间至少留一个定向运输格。
    bool extend(Net& e,int a,int b,vector<int>& path){
        const bool first=b>=0;
        Pin start=e.tips[a];
        int from=at(start.x,start.y), goal=-1;
        int x0=w,x1=0,y0=h,y1=0;
        if(first){
            auto p=e.tips[b];goal=at(p.x,p.y);
            x0=x1=p.x;y0=y1=p.y;
        }else{
            for(int c:e.cells)if(tracks[c].degree){
                int x=c%w,y=c%area/w;
                x0=min(x0,x);x1=max(x1,x);y0=min(y0,y);y1=max(y1,y);
            }
        }
        if(first&&from==goal){path={-1-a,from,-1-b};return true;}
        ++stamp;heap.clear();
        auto cost=[&](int c){
            auto &t=tracks[c];
            return 10+min(300,t.history)+t.use*price;
        };
        // 两个同料口挤在同一空格时，此格必须保留给水平分合流器。
        auto shared=[&](int c){return strict&&e.ends.size()>2&&grid[c].mouths>1;};
        auto enter=[&](int c,int prev,int g){
            auto &t=tracks[c];
            if(prev>=0&&abs(c-prev)==area&&min(c,prev)<area&&shared(c%area))return;
            if(support&&t.degree&&prev>=0&&grid[prev%area].body)return;
            if(t.degree){
                if(first||t.vertical||t.nearZip||t.degree>=4||abs(c-prev)==area||
                    (c<area && (spare[c]&(1<<e.shape))))return;
            }else{
                if(locks[c%area]||ceiling[c%area]>c/area||(c<area&&reserved[c]&&reserved[c]!=1+int(&e-nets.data())))return;
                if(grid[c%area].body)g+=flight==1?22:10;
                g+=cost(c);
            }
            if(t.tag==stamp&&t.best<=g)return;
            // 立管可以连续上升或下降，禁止一段线绕开障碍后又穿过自己原来的列。
            if(strict&&prev>=0&&prev%area!=c%area){
                for(int p=prev;p>=0;p=tracks[p].prev)if(p%area==c%area)return;
            }
            if(support&&grid[c%area].body){
                // 在桥端及分支侧留出柱脚，连续越过屋顶时也限制悬空距离。
                if(prev<0||dist(c,prev)>1)return;
                int span=1;
                for(int p=prev;p>=0&&grid[p%area].body;p=tracks[p].prev)
                    if(++span>4)return;
            }
            t.tag=stamp;t.best=g;t.prev=prev;
            int x=c%w,y=c%area/w;
            int d=max({0,x0-x,x-x1})+max({0,y0-y,y-y1});
            heap.push_back({g+d*11,g,c});push_heap(heap.begin(),heap.end());
        };
        auto jump=[&](int u,int d,int g,int parent){
            int here=u%area, x=here%w,y=here/w;
            if(!inside(x+3*dx[d],y+3*dy[d]))return;
            int inc=dx[d]+w*dy[d], p=here+inc,q=p+inc,r=q+inc;
            if(grid[p].body||grid[q].body||locks[p]||locks[q]||
               (reserved[p]&&p!=from)||reserved[q])return;
            int extra=0;
            for(int j:{p,q})for(int level=0;level<layers;level++){
                int cell=j+level*area;
                if(tracks[cell].degree)return;
                extra+=cost(cell)-10;
            }
            int top=u/area;
            for(int z=top?0:1;z<=(top?0:e.level);z++){
                enter(r+area*z,parent,g+extra+44+2*(z+top));
            }
        };
        int root=at(start.x-dx[start.d],start.y-dy[start.d]);
        enter(from,-1-a,0);
        if(e.kind==2&&e.level&&!shared(from))jump(root,start.d,0,-1-a);
        while(!heap.empty()){
            pop_heap(heap.begin(),heap.end());
            auto item=heap.back();heap.pop_back();
            int u=item.cell,g=item.cost;
            auto &t=tracks[u];
            if(t.best!=g)continue;
            if(u==goal||t.degree){
                if(first)path.push_back(-1-b);
                for(int c=u;c>=0;c=tracks[c].prev)path.push_back(c);
                path.push_back(-1-a); reverse(path.begin(),path.end());
                return true;
            }
            int xy=u%area,x=xy%w,y=xy/w,z=u/area;
            for(int k=0;k<4;k++){
                int d=(k+stamp)%4;
                if(!inside(x+dx[d],y+dy[d]))continue;
                int v=u+dx[d]+w*dy[d];
                if(v==t.prev)continue;
                int bend=(t.prev>=0 && u-t.prev!=v-u)?2:0;
                enter(v,u,g+bend);
                if(e.kind==2&&e.level&&(!support||!grid[xy].body))jump(u,d,g,u);
            }
            if(e.kind==1){
                if(z>0)enter(u-area,u,g+4);
                if(z<e.level)enter(u+area,u,g+4);
            }
        }
        return false;
    }
    void unmark(Net &e){
        for(int c:e.cells){
            auto &t=tracks[c];
            t.degree=0;t.vertical=t.nearZip=false;
            locks[c%area]=0;
        }
    }
    int point(const Net& e,int u)const{
        if(u>=0)return u;
        auto a=e.tips[-1-u];
        return at(a.x-dx[a.d],a.y-dy[a.d]);
    }
    bool mark(Net& e,vector<int>& path){
        for(int j=1;j<int(path.size());j++){
            int a=path[j-1],b=path[j],u=point(e,a),v=point(e,b);
            if(a>=0){
                if(locks[a%area])return false;
                if(!tracks[a].degree++)e.cells.push_back(a);
            }
            if(b>=0){
                if(locks[b%area])return false;
                if(!tracks[b].degree++)e.cells.push_back(b);
            }
            if(u/area==v/area)continue;
            if(u%area==v%area){tracks[u].vertical=tracks[v].vertical=true;continue;}
            int step=(v%area-u%area)/3;
            for(int c:{u%area+step,u%area+2*step}){
                if(locks[c])return false;
                for(int z=0;z<layers;z++){
                    if(tracks[c+z*area].degree)return false;
                    e.cells.push_back(c+z*area);
                }
                locks[c]=1;
            }
        }
        for(auto &p:e.paths){
            for(int i=1;i<int(p.size());i++){
                int a=p[i-1],b=p[i];
                if(a<0||b<0||abs(a-b)>=area||dist(a,b)!=1)continue;
                if(tracks[a].degree>=3)tracks[b].nearZip=true;
                if(tracks[b].degree>=3)tracks[a].nearZip=true;
            }
        }
        return true;
    }
    bool tree(Net& e,int attempt){
        int count=e.ends.size();
        vector<int> todo(count);iota(todo.begin(),todo.end(),0);
        auto end=[&](int id){auto p=e.tips[id];return at(p.x,p.y);};
        int k=pick(count);
        if(attempt%2==0){
            int far=-1;
            for(int i=0;i<count;i++)for(int j=0;j<i;j++)if(dist(end(i),end(j))>far){
                far=dist(end(i),end(j));k=i;
            }
        }
        int b=todo[k];todo.erase(todo.begin()+k);
        while(!todo.empty()){
            int choice=0,best=INF;
            for(int i=0;i<int(todo.size());i++){
                int a=end(todo[i]),v=INF;
                if(b>=0)v=dist(a,end(b))*(attempt%3?1:-1);
                else for(int c:e.cells)if(tracks[c].degree)v=min(v,dist(a,c));
                if(attempt>0)v+=pick(5);
                if(v<best){choice=i;best=v;}
            }
            auto &path=e.paths.emplace_back();
            if(!extend(e,todo[choice],b,path)||!mark(e,path)){
                unmark(e);return false;
            }
            todo.erase(todo.begin()+choice);b=-1;
        }
        unmark(e);
        return true;
    }
    bool route(Net &e,int round){
        if(e.direct){e.paths={{-1,-2}};return true;}
        for(int i=0;i<(e.ends.size()>2?4:1);i++){
            e.paths.clear();e.cells.clear();
            if(tree(e,round+i))return true;
        }
        e.paths.clear();e.cells.clear();return false;
    }
    int connect(int rounds, vector<int>& focus){
        fill(reserved.begin(),reserved.end(),0);fill(spare.begin(),spare.end(),0);
        fill(tracks.begin(),tracks.end(),Track{});
        focus.clear();
        fill(ceiling.begin(),ceiling.end(),0);
        for(int i=0;i<n;i++){
            auto &v=pose(i);
            for(int y=0;y<v.h;y++)for(int x=0;x<v.w;x++){
                int z=layers;
                if(flight && !v.heights.empty() && (flight>1 || min({x,y,v.w-x-1,v.h-y-1})==0))z=max(1,v.heights[x+y*v.w]);
                ceiling[at(x+pos[i].x,y+pos[i].y)]=z;
            }
            for(auto p:v.spare){
                int x=pos[i].x+p.x,y=pos[i].y+p.y;
                if(inside(x,y))spare[at(x,y)]|=p.d;
            }
        }
        for(auto &e:nets){
            e.paths.clear();e.cells.clear();
            if(!e.direct)for(auto a:e.tips)reserved[at(a.x,a.y)]=1+int(&e-nets.data());
        }
        int least=INF,stale=0;
        vector<int> blocked;
        vector<bool> redo(m,true);
        for(int round=0;round<rounds;round++){
            price=15+min(round*10,140);
            shuffle(order.begin(),order.end(),rng);
            for(int i:order)if(redo[i]){
                auto &e=nets[i];
                for(int c:e.cells)tracks[c].use--;
                route(e,round);
                for(int c:e.cells)tracks[c].use++;
            }
            int errors=0;
            blocked.clear();
            for(int i:order){
                auto &e=nets[i];
                redo[i]=e.paths.empty();
                if(redo[i])errors+=8;
                for(int c:e.cells)if(tracks[c].use>1){
                    tracks[c].history+=14;
                    errors++;redo[i]=true;
                }
                if(redo[i])for(auto a:e.ends)blocked.push_back(a.id);
            }
            if(!errors)return 0;
            if(errors<least){least=errors;focus=blocked;stale=0;}
            else if(++stale>6)break;
        }
        return least;
    }
    int repair(int tries){
        vector<int> focus;
        int best=connect(15,focus);
        if(!best||mobile.empty())return best;
        vector<Place> record=pos;
        vector<int> candidates;
        int current=best;
        for(int attempt=0;attempt<tries;attempt++){
            vector<Place> previous=pos;
            if(attempt%12==11){pos=record;current=best;prepare();}
            for(int rep=0;rep<1+int(attempt%5==4);rep++){
                int i=focus.empty()||pick(4)==0?mobile[pick(mobile.size())]:focus[pick(focus.size())];
                if(find(mobile.begin(),mobile.end(),i)==mobile.end())i=mobile[pick(mobile.size())];
                for(int tries=0;tries<60;tries++){
                    Place old=pos[i],p=proposal(i);
                    if(p.x==old.x&&p.y==old.y&&p.v==old.v)continue;
                    auto was=score;
                    move(i,p);
                    if(!score.overlap&&!score.blocked&&score.length-was.length<150)break;
                    move(i,old);
                }
            }
            int faults=connect(10,candidates);
            if(!faults)return 0;
            if(faults<best){best=faults;record=pos;}
            if(faults<=current||pick(20)==0){
                current=faults; focus=candidates;
            }else{
                pos=previous;prepare();
            }
        }
        return best;
    }
    int read(){
        int seed;
        if(scanf("%d%d%d%d%d",&n,&m,&w,&h,&seed)!=5||n<1||m<1||n>3000||m>6000||
           w<1||h<1||w>2048||h>2048||w*h>1048576)return 1;
        rng.seed(seed);area=w*h;
        pos.resize(n);parts.resize(n);nets.resize(m);order.resize(m);
        grid.resize(area);ceiling.resize(area);reserved.resize(area);spare.resize(area);locks.resize(area);
        tracks.resize(area*layers);iota(order.begin(),order.end(),0);
        for(int i=0;i<n;i++){
            auto &p=parts[i];int count;
            if(scanf("%d%d",&p.outside,&count)!=2||p.outside<0||count<1||count>4096)return 1;
            p.poses.resize(count);int first=-1;
            for(int k=0;k<count;k++){
                auto &v=p.poses[k];int np,extra,roof;
                if(scanf("%d%d%d%d%d",&v.w,&v.h,&np,&extra,&roof)!=5||v.w<=0||v.h<=0||np<p.outside||
                   np>64||extra<0||extra>128||v.w>2048||v.h>2048)return 1;
                if(k&&np!=int(p.poses[0].pins.size()))return 1;
                if(v.w<=w&&v.h<=h)first=k;
                if(roof){
                    v.heights.resize(v.w*v.h);
                    for(int &z:v.heights)if(scanf("%d",&z)!=1||z<0)return 1;
                }
                v.pins.resize(np);v.spare.resize(extra);
                for(auto &a:v.pins)
                    if(scanf("%d%d%d",&a.x,&a.y,&a.d)!=3||a.x<0||a.x>=v.w||a.y<0||a.y>=v.h||a.d<0||a.d>3)return 1;
                for(auto &a:v.spare)
                    if(scanf("%d%d%d",&a.x,&a.y,&a.d)!=3||a.x< -1||a.x>v.w||a.y< -1||a.y>v.h)return 1;
            }
            if(first<0)return 1;
            pos[i]={pick(w),pick(h),first};clampBox(i,pos[i]);
        }
        vector<bool> dependent(n);
        for(int i=0;i<m;i++){
            auto &e=nets[i];int count;
            if(scanf("%d%d%d%d",&e.kind,&e.level,&e.shape,&count)!=4||count<2||count>2000||
               e.kind<0||e.kind>2||e.level<0||e.level>=layers||e.shape<0||e.shape>=16)return 1;
            e.ends.resize(count);e.tips.resize(count);
            for(auto &p:e.ends){
                if(scanf("%d%d",&p.id,&p.slot)!=2||p.id<0||p.id>=n||p.slot<0||p.slot>=int(pose(p.id).pins.size()))return 1;
                auto &list=parts[p.id].nets;
                if(find(list.begin(),list.end(),i)==list.end())list.push_back(i);
            }
        }
        for(int j=0;j<m;j++){
            auto &e=nets[j];if(e.ends.size()!=2||e.ends[0].id==e.ends[1].id)continue;
            int i=e.ends[1].id;
            if(parts[i].outside||parts[i].nets.size()!=1||pose(i).pins.size()!=1)continue;
            int mask=0;
            for(auto &v:parts[i].poses)if(v.w==1&&v.h==1)mask|=1<<v.pins[0].d;
            if(mask==15&&all_of(parts[i].poses.begin(),parts[i].poses.end(),[](auto &v){return v.w==1&&v.h==1;})){
                parts[e.ends[0].id].followers.push_back(j);dependent[i]=true;
            }
        }
        for(int i=0;i<n;i++)if(!dependent[i])active.push_back(i);
        return active.empty();
    }
public:
    int run(){
        if(read())return 1;
        int steps,tries,warm;
        if(scanf("%d%d%d%d",&steps,&tries,&warm,&flight)!=4||steps<0||steps>5000000||tries<0||tries>20000)return 1;
        strict=flight>=3;
        support=flight>=6;
        flight%=3;
        mobile=active;
        if(warm)for(int i=0;i<n;i++){
            auto &p=pos[i];
            Place initial=p;
            if(scanf("%d%d%d",&p.x,&p.y,&p.v)!=3)return 1;
            if(p.v<0){p=initial;continue;}
            if(warm==2)mobile.erase(remove(mobile.begin(),mobile.end(),i),mobile.end());
            if(p.v>=int(parts[i].poses.size())||
               pose(i).w>w||pose(i).h>h)return 1;
            clampBox(i,p);
        }
        pack(steps,warm==1);
        int bad=score.overlap||score.blocked?10000+score.overlap+score.blocked:repair(tries);
        printf("%d %d %d %d %d\n",bad,score.overlap,score.blocked,score.length,score.clearance);
        for(auto p:pos)printf("%d %d %d\n",p.x,p.y,p.v);
        if(!bad)for(auto &e:nets)for(auto &path:e.paths){
            for(int c:path)printf("%d ",c);
            puts("");
        }
        return 0;
    }
};
}
