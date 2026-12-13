| Escenario | Rodilla (VUs) | X en la rodilla (req/s) | X máx. (req/s) | R a 1 VU (ms) | R a 2000 VUs (ms) | Errores | Cuello de botella | CPU primario en saturación | CPU standby en saturación | CPU réplicas en saturación |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 réplica, lecturas en el primario (`N1-r1-1-replica`) | 300 | 159.92 | 167.7 | 7.2 | 13443.8 | 0 | collaboration_api (por réplica) | 42 % | 2 % | 100 % |
| 3 réplicas (Load Balancer), lecturas en el primario (`A1-r1-sin-lecturas`) | 500 | 366.22 | 378.53 | 7.2 | 4521.5 | 0 | board_db (primario) | 100 % | 1 % | 85 % |
| 3 réplicas + lecturas en primario y standby (`A2-r1-con-lecturas`) | 400 | 384.0 | 390.55 | 7.7 | 4791.1 | 0 | collaboration_api (por réplica) | 81 % | 77 % | 101 % |
