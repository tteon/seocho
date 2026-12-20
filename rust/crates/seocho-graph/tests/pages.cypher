// Disposable empty fixture only. Pass ws, n and factor as parameters.
CREATE (l:Library {name:'North',_workspace_id:$ws})
CREATE (l)-[:PRINTED {_workspace_id:$ws,state:'draft',pages:7000000}]->(:Edition {_workspace_id:$ws})
CREATE (l)-[:PRINTED {_workspace_id:'other',state:'issued',pages:7000000}]->(:Edition {_workspace_id:$ws})
CREATE (l)-[:PRINTED {_workspace_id:$ws,state:'issued',pages:7000000}]->(:Edition {_workspace_id:'other'})
CREATE (:Library {name:'North',_workspace_id:$ws,_superseded_by:'new'})-[:PRINTED {_workspace_id:$ws,state:'issued',pages:7000000}]->(:Edition {_workspace_id:$ws})
CREATE (l)-[:PRINTED {_workspace_id:$ws,state:'issued',pages:7000000,_superseded_by:'new'}]->(:Edition {_workspace_id:$ws})
CREATE (l)-[:PRINTED {_workspace_id:$ws,state:'issued',pages:7000000}]->(:Edition {_workspace_id:$ws,_superseded_by:'new'})
WITH l UNWIND range(1,$n) AS i CREATE (l)-[r:PRINTED {_workspace_id:$ws,state:'issued',pages:i*$factor}]->(:Edition {_workspace_id:$ws})
RETURN count(r) AS n, sum(r.pages) AS pages
