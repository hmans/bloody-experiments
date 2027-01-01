#include <arpa/inet.h>
#include <netinet/tcp.h>
#include <unistd.h>
#include <algorithm>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdio>
#include <cstring>
#include <mutex>
#include <string>
#include <thread>
#include <vector>
#include <cstdlib>
using namespace std;
using Clock=chrono::steady_clock;
using ns=chrono::nanoseconds;
using U=uint64_t;
U now(){return chrono::duration_cast<ns>(Clock::now().time_since_epoch()).count();}
#define CHECK(x) do {if(!(x)){fprintf(stderr,"failed at line %d: %s\n",__LINE__,#x); exit(2);}}while(0)
int N,port,B,window; bool flow,fan; U begin_ns,stop_ns,rate;
string ping,pong;
string frame(int op,int id,string topic="",int len=0){
    uint32_t size=htonl(7+topic.size()+len),sid=htonl(id);
    return string((char*)&size,4)+char(op)+char(topic.size())+char(0)+string((char*)&sid,4)+topic;
}
void put(int fd,const string& buf){
    size_t i=0;
    while(i<buf.size()){
        auto n=send(fd,buf.data()+i,buf.size()-i,0);
        CHECK(n>0);i+=n;
    }
}
string take(int fd,int n){
    string s(n,0);CHECK(recv(fd,&s[0],n,MSG_WAITALL)==n);return s;
}
void barrier(int fd,string cmd=""){
    put(fd,cmd+ping);
    for(;;){
        auto r=take(fd,pong.size());
        if(r==pong)return;
        CHECK(!flow && r==ping);put(fd,pong);
    }
}
int dial(){
    int fd=socket(AF_INET,SOCK_STREAM,0); CHECK(fd>=0);
    sockaddr_in a{};a.sin_family=AF_INET;a.sin_port=htons(port);a.sin_addr.s_addr=htonl(INADDR_LOOPBACK);
    int one=1;setsockopt(fd,IPPROTO_TCP,TCP_NODELAY,&one,sizeof(one));
    timeval tv={8,0};setsockopt(fd,SOL_SOCKET,SO_RCVTIMEO,&tv,sizeof(tv));
    CHECK(connect(fd,(sockaddr*)&a,sizeof(a))==0);
    if(!flow){
        string line;do{line+=take(fd,1);}while(line.back()!='\n');
        CHECK(line.find("INFO ")==0);
        barrier(fd,"CONNECT {\"verbose\":false,\"pedantic\":false}\r\n");
    }
    return fd;
}
struct alignas(128) Lane {
    int pub,sub; vector<string> tx,rx;
    mutex m;condition_variable cv; U ack[64]={},sent=0;
    U delivered=0,last=0;
    vector<U> latency=vector<U>(200001),planned=vector<U>(200001);
} lanes[64];
atomic<int> ready{0};atomic<bool> go{false};
void waitStart(){ready++;while(!go.load())this_thread::sleep_for(ns(100000));this_thread::sleep_until(Clock::time_point(ns(begin_ns)));}
void publish(int id){
    auto &l=lanes[id];
    string packet=l.tx[0]+string(128,'x')+(flow?"":"\r\n"),buf;
    int stride=packet.size(),off=l.tx[0].size();
    for(int k=0;k<B;k++)buf+=l.tx[k%l.tx.size()]+packet.substr(off);
    U batch=0; int receivers=fan?N:1;
    U step=rate?U(B)*N*receivers*1000000000/rate:0;
    waitStart();
    for(;;){
        U due=begin_ns+batch*step+id*step/N;
        if(rate && due>=stop_ns)break;
        if(rate)this_thread::sleep_until(Clock::time_point(ns(due)));
        if(batch>=U(window)){
            unique_lock<mutex> lock(l.m);
            CHECK(l.cv.wait_for(lock,chrono::seconds(6),[&]{
                return *min_element(l.ack,l.ack+receivers)>batch-window;
            }));
        }
        if(!rate && now()>=stop_ns)break;
        for(int k=0;k<B;k++){
            U seq=batch*B+k;
            char *p=&buf[k*stride+off];p[0]=char(id);
            memcpy(p+1,&seq,8);memcpy(p+17,&due,8);
        }
        U stamp=now();
        for(int k=0;k<B;k++)memcpy(&buf[k*stride+off+9],&stamp,8);
        put(l.pub,buf);batch++;
    }
    U end=batch*B;l.sent=end;
    char *p=&packet[off];p[0]=char(id);memcpy(p+1,&end,8);p[25]='!';
    put(l.pub,packet);barrier(l.pub);
}
void consume(int id){
    auto &l=lanes[id];auto &head=l.rx[0];
    int off=head.size(),stride=off+128+(flow?0:2),done=0;
    string pad=string(102,'x')+(flow?"":"\r\n");
    U seq[64]={};bool ended[64]={};
    char buf[65536];int used=0;
    waitStart();
    while(done<(fan?N:1)){
        int n=recv(l.sub,buf+used,sizeof(buf)-used,0);U t=now();
        CHECK(n>0);used+=n;int at=0;
        while(at<used){
            if(!flow && used-at>=6 && !memcmp(buf+at,"PING\r\n",6)){
                put(l.sub,pong);at+=6;continue;
            }
            if(used-at<stride)break;
            CHECK(!memcmp(buf+at,l.rx[seq[id]%l.rx.size()].data(),off));
            char *p=buf+at+off;at+=stride;
            int sender=(unsigned char)p[0];
            CHECK(sender<N && (fan||sender==id) && !ended[sender]);
            U index,stamp,due;memcpy(&index,p+1,8);memcpy(&stamp,p+9,8);memcpy(&due,p+17,8);
            CHECK(index==seq[sender] && !memcmp(p+26,pad.data(),pad.size()));
            if(p[25]=='!'){ended[sender]=true;done++;continue;}
            CHECK(p[25]=='x' && stamp<=t && stamp>=begin_ns);
            l.latency[min<U>(200000,(t-stamp)/1000)]++;
            if(rate)l.planned[min<U>(200000,(t-due)/1000)]++;
            l.last=t;l.delivered++;
            if(++seq[sender]%B==0){
                auto &src=lanes[sender];
                lock_guard<mutex> lock(src.m);
                src.ack[fan?id:0]=seq[sender]/B;
                src.cv.notify_one();
            }
        }
        used-=at;memmove(buf,buf+at,used);
    }
    CHECK(used==0);
    barrier(l.sub);
}
U p99(vector<U>&h,U n){
    U count=0;for(U i=0;i<h.size();i++){count+=h[i];if(count*100>=99*n)return i+1;}
    return 0;
}
int main(int argc,char**argv){
    CHECK(argc==7);
    flow=string(argv[1])=="flow";port=atoi(argv[2]);N=atoi(argv[3]);fan=false;rate=atoll(argv[5]);
    CHECK(N>0&&N<=64);
    int mode=atoi(argv[4]); fan=false; B=64;window=2;

    ping=flow?frame(4,0):"PING\r\n";pong=flow?frame(6,0):"PONG\r\n";
    int base=port, subjects=atoi(argv[5]);rate=0;
    for(int i=0;i<N;i++){
        auto &l=lanes[i];
        port=base+(mode==3?1+i%2:mode);
        l.sub=dial();port=base;l.pub=dial();
        string cmds;
        for(int j=0;j<abs(subjects);j++){
            string topic="events."+to_string(10000+i*64+j);
            string sid=to_string(100+j);
            cmds+=flow?frame(2,100+j,topic+".*"):"SUB "+topic+".* "+sid+"\r\n";
            topic+=".x";
            if(subjects<0 && j) continue;
            l.tx.push_back(flow?frame(1,0,topic,128):"PUB "+topic+" 128\r\n");
            l.rx.push_back(flow?frame(5,100+j,topic,128):"MSG "+topic+" "+sid+" 128\r\n");
        }
        barrier(l.sub,cmds);barrier(l.pub);
    }
    vector<thread> threads;
    for(int i=0;i<N;i++){threads.emplace_back(consume,i);threads.emplace_back(publish,i);}
    while(ready<2*N)this_thread::sleep_for(chrono::milliseconds(1));
    puts("READY");fflush(stdout);CHECK(getchar()=='g');
    begin_ns=now()+10000000;stop_ns=begin_ns+U(atof(argv[6])*1e9);go=true;
    for(auto &t:threads)t.join();
    U total=0,sent=0,last=0,least=~U(0);
    for(int i=0;i<N;i++){
        auto &l=lanes[i];total+=l.delivered;sent+=l.sent;least=min(least,l.sent);last=max(last,l.last);
        if(i)for(int j=0;j<=200000;j++){lanes[0].latency[j]+=l.latency[j];lanes[0].planned[j]+=l.planned[j];}
    }
    CHECK(least>0 && total==sent*(fan?N:1));
    printf("%llu %llu %.9f %llu %llu %llu\n",sent,total,(max(stop_ns,last)-begin_ns)/1e9,p99(lanes[0].latency,total),p99(lanes[0].planned,total),least);
}
