import subprocess, sys
out=open(sys.argv[1],'w')
O='https://hby8cyb748-del.github.io'
urls=['https://www.nemweb.com.au/REPORTS/CURRENT/Dispatch_SCADA/','https://nemweb.com.au/Reports/Current/Dispatch_SCADA/','http://nemweb.com.au/Reports/Current/Dispatch_SCADA/','https://www.nemweb.com.au/REPORTS/CURRENT/PDPASA_DUIDAvailability/','https://visualisations.aemo.com.au/aemo/apps/api/report/ELEC_NEM_SUMMARY','https://raw.githubusercontent.com/github/gitignore/main/README.md']
for u in urls:
    for extra in ([],['-X','OPTIONS','-H','Access-Control-Request-Method: GET']):
        r=subprocess.run(['curl','-s','-m','40','-o','/dev/null','-D','-','-H','Origin: '+O,*extra,u],capture_output=True,text=True).stdout
        keep=[l for l in r.splitlines() if l.lower().startswith(('http/','access-control','cache-control','server','content-type','location','x-cache','age'))]
        out.write(('OPTIONS ' if extra else 'GET ')+u+'\n   '+'\n   '.join(keep)+'\n')
out.close(); print(open(sys.argv[1]).read())
